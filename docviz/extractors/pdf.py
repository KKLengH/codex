"""PDF 提取：PyMuPDF 为主（保留字号用于标题识别），pypdf 为回退。"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path

from ..config import HEADER_FOOTER_MAX_LEN, Config
from ..models import DocumentModel, TableBlock
from .base import BaseExtractor, ExtractError, build_model, ends_sentence

_PAGE_NUM = re.compile(r"^[\s\-—–·.第页]*\d+[\s\-—–·.页]*$")
_DIGITS = re.compile(r"\d+")


def _mupdf():
    """PyMuPDF 1.25+ 提供 pymupdf 包名，旧版为 fitz，两者兼容。"""
    try:
        import pymupdf

        return pymupdf
    except Exception:
        try:
            import fitz  # type: ignore[no-redef]

            return fitz
        except Exception:
            return None


def _norm_noise(text: str) -> str:
    """页码这类只有数字差异的行归一化后参与重复统计。"""
    return _DIGITS.sub("", text).strip()


def _rebuild_tables(pending: list[tuple[int, str]], table_grids: list, cfg) -> int:
    """并发调模型重建可疑表格；返回成功张数。

    为什么并发：16 张表串行调用实测 +100 秒（78s → 179s），用户等不起。
    `max_workers=6` 是经验值 —— 再高容易撞 API 限流，收益也不明显。
    """
    if not pending:
        return 0
    from concurrent.futures import ThreadPoolExecutor

    from ..analyzers.llm_table import parse_table

    def work(item: tuple[int, str]) -> tuple[int, dict | None]:
        idx, body = item
        return idx, parse_table(body, body, cfg)

    ok = 0
    try:
        with ThreadPoolExecutor(max_workers=6) as ex:
            for idx, st in ex.map(work, pending):
                if not st:
                    continue
                grid = [list(st["columns"])] + [
                    [str(c) for c in r] for r in st["rows"]]
                # **重建后内容不能明显变少**。模型可能把结构理解对了、
                # 但只读到表头区域（数据在 bbox 外，比如跨页），
                # 于是输出一张"列名很漂亮、数据全空"的表 ——
                # 实测这让 5 张原本有数值列的表变成了空表（70 → 65）。
                # 判据是**非空单元格数**，不是行数：空行不算内容。
                old_grid = table_grids[idx][0]
                old_fill = sum(1 for r in old_grid for c in r if str(c or "").strip())
                new_fill = sum(1 for r in grid for c in r if str(c or "").strip())
                if old_fill and new_fill < old_fill * 0.8:
                    continue
                page = table_grids[idx][1]
                table_grids[idx] = (grid, page)
                ok += 1
    except Exception:
        pass
    return ok


def _needs_llm_table(grid: list[list[str]]) -> bool:
    """这张表的本地解析结果是不是**结构可疑**，值得交给模型重建。

    只判两条，都是可复核的：

      ① 第 0 行不像表头（表头缺失 / 直接是数据 / 是碎片）；
      ② 行宽不一致（合并单元格没处理好，后续会整行左移）。

    实测 186 页半年报 74 张表里 24 张命中，其余 50 张本地解析已经够用 ——
    全量送模型是浪费。
    """
    if not grid or len(grid) < 2:
        return True
    if not _looks_header_like(grid[0]):
        return True
    return len({len(r) for r in grid}) > 1


def _header_from_bottom(words: list, tb, grid: list[list[str]]) -> list[str] | None:
    """表头在**上一页底部**时，从上一页末尾取词按列对齐。

    形态：表格从页面顶部开始（`bbox[1]` 很小），表头在上一页最后一行。
    实测 186 页半年报的页 23 / 40 / 42 都是这样 —— 表头跑到了上一页，
    `_header_from_above` 只能看到本页的页眉（"XX公司2026年半年度报告全文"），
    永远找不到真表头。

    **列边界怎么对齐**：两页的版面宽度通常一致，所以把当前页的列边界
    按**比例映射**到上一页的文本范围。不做精确的列检测 —— 那需要上一页的
    表格结构，而我们只想要一行表头。

    判据与 `_header_from_above` 一致：至少一半列有内容、不含纯数值。
    """
    if not words or not grid:
        return None
    bottom = max((w[3] for w in words), default=0.0)
    band = [w for w in words if w[3] >= bottom - 60]
    if len(band) < 2:
        return None
    cells = tb.rows[0].cells
    xs0 = [r[0] for r in cells if r]
    xs1 = [r[2] for r in cells if r]
    if not xs0 or not xs1:
        return None
    x0, x1 = min(xs0), max(xs1)
    w0 = min((w[0] for w in words), default=0.0)
    w1 = max((w[2] for w in words), default=0.0)
    if x1 <= x0 or w1 <= w0:
        return None
    out: list[str] = []
    for rect in cells:
        if not rect:
            out.append("")
            continue
        a = (rect[0] - x0) / (x1 - x0) * (w1 - w0) + w0
        b = (rect[2] - x0) / (x1 - x0) * (w1 - w0) + w0
        inside = [w for w in band if a - 3 <= (w[0] + w[2]) / 2 <= b + 3]
        inside.sort(key=lambda w: w[0])
        out.append(" ".join(w[4] for w in inside))
    filled = sum(1 for c in out if c.strip())
    if filled < max(2, len(out) // 2):
        return None
    if any(re.fullmatch(r"[\d.,%]+", c.strip()) for c in out if c.strip()):
        return None
    return out


def _looks_header_like(row: list[str]) -> bool:
    """轻量版表头判据。

    不复用 `planner.records._looks_header`：那是规划层的判据（含年份表头、
    数字碎片等一整套规则），提取层引它会形成跨层依赖，而且两层的关注点不同
    —— 这里只需要判断"这一行像不像表头，需不需要往上找"。
    """
    cells = [str(c or "").strip() for c in row]
    filled = [c for c in cells if c]
    if len(filled) < max(2, len(cells) // 2):
        return False
    return not any(re.fullmatch(r"-?[\d.,]+%?", c) for c in filled)


def _header_from_above(words: list, tb, grid: list[list[str]]) -> list[str] | None:
    """表格上方的文本带里，按列边界取表头；取不到就返回 None。

    为什么需要：186 页半年报里 23 张表的表头**根本不在表格网格里** ——
    `find_tables` 的框从表头下面那条线才开始，表头被当成正文了。
    实测的三种形态：

        页 8  `股票简称 | 药易购`      → 键值对表，row0 本来就是数据
        页 23 `'' | ''`               → row0 全空，表头在上方
        页 99 `1 年以内 | 418,502,894.12` → row0 直接是数据（账龄表）

    判据（全部满足才认）：

      ① 文本带里的词**不落在表格内部**（`y < 表格顶边`）；
      ② 至少一半的列有内容（防止把章节标题当成表头）；
      ③ 取到的内容里**没有数值**（表头不会是数字）。

    不做这一步的代价：这些表的列名退化成 `列1/列2`，
    `_num_cols` 把 `列N` 排除后，整张表在数值视角里彻底作废。
    """
    if not tb.rows or not grid:
        return None
    top = tb.bbox[1]
    band = [w for w in words if top - 42 <= (w[1] + w[3]) / 2 < top - 1]
    if not band:
        return None
    cells = tb.rows[0].cells
    out: list[str] = []
    for rect in cells:
        cx0, cx1 = rect[0], rect[2]
        inside = [w for w in band if cx0 - 2 <= (w[0] + w[2]) / 2 <= cx1 + 2]
        inside.sort(key=lambda w: (round(w[1]), w[0]))
        out.append(" ".join(w[4] for w in inside))
    filled = sum(1 for c in out if c.strip())
    if filled < max(2, len(out) // 2):
        return None
    if any(re.fullmatch(r"[\d.,%]+", c.strip()) for c in out if c.strip()):
        return None
    return out


_HDR_LLM_SYS = """你会看到一张表格的「前几行数据」和「上一页出现过的几行候选表头」。
请判断：候选表头里哪一个（如果有）是这张表的表头？

判据：
- 列数必须与数据行相同
- 候选里的每个名字要能对上数据列的内容（如「金额」列放的是数字）

**只能从候选里选，不能自己编。** 找不到就返回 -1。
输出 JSON：{"pick": 0, "reason": "..."}"""


def _header_from_prev_by_llm(prev_heads: list[list[str]], grid: list[list[str]],
                             cfg) -> list[str] | None:
    """表头在上一页时，让模型**从候选里选**，而不是几何对齐。

    ## 为什么几何对齐失败、模型能做

    几何方法（按列边界比例把上一页末尾的词映射过来）试过，失败了：
    上一页末尾往往还是数据行，映射过来就是
    `各152 四川合纵药 子公司名称的28,301,900` —— **错的列名比没有更糟**。

    模型做的是**选择题**，不是生成题：
    给它「本页数据前 4 行」+「上一页所有表的首行」，问哪个是表头。
    实测第 23 页那张 7 列的表，模型选了第 22 页的
    `['', '本报告期末', 'None', '上年末', 'None', '比重增减', '重大变动说明']`，
    理由是"数据行有 7 列，候选 2 也有 7 列；列名与数据内容对应" —— 完全正确。

    ## 三道校验（任何一道不过就放弃，保持原样）

    ① 列数必须与数据行相同
    ② pick 必须是有效索引
    ③ 返回的必须是候选原样（模型不能改字）
    """
    if not prev_heads or not grid or len(grid) < 3:
        return None
    if not getattr(cfg.llm, "table_ready", False):
        return None
    width = len(grid[0])
    cands = [h for h in prev_heads if len(h) == width]
    if not cands:
        return None
    try:
        import json

        from ..analyzers.llm_extract import chat_json

        body = [[str(c).strip()[:16] for c in row] for row in grid[:4]]
        user = (f"【数据前 4 行】\n{json.dumps(body, ensure_ascii=False)}\n\n"
                "【候选表头】\n"
                + "\n".join(f"{i}: {json.dumps(c, ensure_ascii=False)}"
                            for i, c in enumerate(cands)))
        out = chat_json(_HDR_LLM_SYS, user, cfg, temperature=0.0,
                        audit=getattr(cfg, "llm_audit", None))
    except Exception:
        return None
    if not isinstance(out, dict):
        return None
    try:
        idx = int(out.get("pick", -1))
    except (TypeError, ValueError):
        return None
    if 0 <= idx < len(cands):
        picked = [str(x).strip() for x in cands[idx]]
        if len(picked) == width:
            return picked
    return None


def _grid_from_words(words: list, tb) -> list[list[str]]:
    """用**词级坐标**重建表格单元格，而不是用 `tb.extract()`。

    为什么必须这样：`Table.extract()` 是"按文本块顺序拼接"，
    遇到财务表格里那些用空格/逗号做对齐的数字就会拼碎。
    实测 2026 年半年报（186 页）：

        原文 2,180,537,149.98  →  extract() 给出 `2 180 537 149 98\\n, , , .`
        原文 0.80%             →  extract() 给出 `0 80%` + 下一行的 `.`

    而同一页的 `page.get_text("words")` 里，`2,180,537,149.98` 是**一个完整的词**。
    所以：**网格结构用 `find_tables`（它认行列很准），单元格内容用 words 按坐标填**。

    后果有多严重：单元格值全是 `22 063 , , 524 49 .` 这种碎片时，
    `looks_numeric` 判它非数值 → 整张财务表被判成"类别表" →
    排名/趋势/分布这些数值视角一个都不触发。74 张表、592 行记录进来了，
    但一条分析都产不出来。
    """
    grid: list[list[str]] = []
    for row in tb.rows:
        cells: list[str] = []
        for rect in row.cells:
            # 合并单元格的占位是 `None`（PyMuPDF 用 None 表示"这一格被上面/左边跨掉了"）。
            # 不判空会直接 `TypeError: 'NoneType' object is not subscriptable`，
            # 整份 PDF 的提取就此失败 —— 半年报第 23 页实测踩到。
            if not rect:
                cells.append("")
                continue
            x0, y0, x1, y1 = rect[0], rect[1], rect[2], rect[3]
            inside = [
                w for w in words
                # 用**词的中心点**判断归属：边界上的词容易同时落进两个格子，
                # 按四角包含会让同一个数出现在相邻两列。
                if x0 <= (w[0] + w[2]) / 2 <= x1 and y0 <= (w[1] + w[3]) / 2 <= y1
            ]
            # 同一格内按行、再按 x 排序 —— 多行单元格（`归属于上市公司股东\n的净利润`）要按行拼
            inside.sort(key=lambda w: (round(w[1]), w[0]))
            text = " ".join(w[4] for w in inside)
            # 数字被拆成多个词时粘回去（`2 180` → `2180`），
            # 但 `2 个` 不动（「个」不是数字）。
            text = re.sub(r"(?<=\d)\s+(?=\d)", "", text)
            cells.append(text)
        grid.append(cells)
    return grid


class PDFExtractor(BaseExtractor):
    file_type = "pdf"
    extensions = (".pdf",)

    # ---------- 主入口 ----------
    def extract(self, path: Path, cfg: Config) -> DocumentModel:
        if _mupdf() is None:
            return self._by_pypdf(path, cfg)
        try:
            return self._by_mupdf(path, cfg)
        except ExtractError:
            raise
        except Exception as exc:  # 文件损坏、结构异常等统一回退
            try:
                return self._by_pypdf(path, cfg)
            except Exception:
                raise ExtractError(
                    "PDF 解析失败：文件可能已损坏",
                    f"底层错误：{exc}。可尝试用浏览器或 Acrobat 另存一份新 PDF 再上传",
                    "pdf",
                )

    # ---------- PyMuPDF ----------
    def _by_ocr(self, path: Path, cfg: Config):
        """扫描件兜底：没有文本层时用 OCR。返回 (lines, note) 或 None。

        为什么单独一个方法、而不是塞进主循环：OCR 路径**没有表格、没有坐标**，
        和原生 PDF 的流程完全不同（主循环的核心是 `find_tables` + 词级坐标）。
        硬塞进同一个循环会让两边都难读，而且 `doc` 已经关闭了。
        """
        from . import ocr as ocrmod
        # `parse_table` 在模块顶层没导入（只在 `_rebuild_tables` 内部局部导入），
        # 这里必须单独导入，否则 OCR 路径会 NameError。
        from ..analyzers.llm_table import parse_table

        mupdf = _mupdf()
        if mupdf is None:
            return None
        try:
            doc = mupdf.open(str(path))
        except Exception:
            return None
        try:
            if not ocrmod.is_scanned(doc):
                return None                      # 不是扫描件，交给 pypdf 兜底
            if not ocrmod.ocr_available():
                raise ExtractError(
                    "这份 PDF 是扫描件（图片型），没有文本层，需要 OCR 组件才能分析",
                    hint="安装 OCR 组件：pip install rapidocr-onnxruntime opencv-python-headless",
                )
            pages, n = ocrmod.ocr_document(doc, cfg.ocr_max_pages)
        finally:
            doc.close()
        lines: list[tuple[str, float, int]] = []
        tables: list[tuple[list[list[str]], int]] = []
        weak_pages: list[int] = []        # 数字密集但没还原出表格的页
        for i, txt in enumerate(pages):
            page_lines = [l.strip() for l in (txt or "").split("\n") if l.strip()]
            for ln in page_lines:
                lines.append((ln, 10.0, i))
            # **表格还原交给模型**。OCR 的文本块是"整行"（实测 62% 的行只有 1 个块），
            # 拿不到列坐标，纯几何分列走不通。但模型能读懂
            # 「营业收入 2,180,537,149.98 2,163,239,059.01 0.80%」这种行，
            # 直接给出列名和每行。实测 5 列 10 行的财务表一次就对。
            if cfg.llm.table_ready and len(page_lines) >= 5:
                body = "\n".join(f"行{j + 1}: {ln}" for j, ln in enumerate(page_lines))
                try:
                    st = parse_table(body, body, cfg)
                except Exception:
                    st = None
                if st and st.get("is_table"):
                    cols = [str(c) for c in (st.get("columns") or [])]
                    rows = [list(map(str, r)) for r in (st.get("rows") or [])]
                    if len(cols) >= 2 and len(rows) >= 2:
                        tables.append(([cols] + rows, i))
                    else:
                        weak_pages.append(i + 1)
                elif sum(1 for ln in page_lines
                         if len(re.findall(r"\d", ln)) >= 3) >= 3:
                    # 数字密集却没出表 → 多半是 OCR 本身把数字切碎了
                    # （实测某页 `46,269,203.3` 少一位、`2. 39%` 多空格）。
                    # **宁可不给表，也不给错的表**，但要让用户知道这一页没读好。
                    weak_pages.append(i + 1)
        if not lines:
            return None
        note = f"扫描件（图片型 PDF）：已对前 {n} 页做 OCR"
        note += f"，其中 {len(tables)} 张表由模型还原" if tables else "；OCR 结果没有表格结构"
        if weak_pages:
            note += (f"；第 {'、'.join(map(str, weak_pages))} 页数字密集但 OCR 质量不足，"
                     "未能还原表格（宁可不给表，也不给错的表）—— "
                     "这些页的金额与数量不会进入本次分析，"
                     "需要用到它们时请对照原件")
        return lines, tables, note

    def _by_mupdf(self, path: Path, cfg: Config) -> DocumentModel:
        mupdf = _mupdf()
        if mupdf is None:  # pragma: no cover
            return self._by_pypdf(path, cfg)

        doc = mupdf.open(str(path))
        try:
            if doc.needs_pass:
                if not doc.authenticate(""):
                    raise ExtractError(
                        "该 PDF 已加密，无法提取文本",
                        "请上传无打开密码的版本，或先用 Acrobat / 预览工具移除口令",
                        "pdf",
                    )
            total_pages = doc.page_count
            limit = min(total_pages, cfg.max_pages)
            pages_meta = doc.metadata or {}

            lines: list[tuple[str, float, int]] = []  # (文本, 字号, 页码)
            table_grids: list[tuple[list[list[str]], int]] = []   # (网格, 页号)
            # 形状像表、但被小表门槛挡下来的（页号, 行数, 列数）。
            # 只为"不静默丢数据"而记：报告里要告诉用户哪几页有东西没进来。
            dropped_tables: list[tuple[int, int, int]] = []
            llm_tables = 0            # 有几张表用了模型重建（审计用）
            pending: list[tuple[int, str]] = []   # (表格下标, 区域文本) 待模型重建
            _prev_words_cache: dict[int, list] = {}   # 页号 → 该页的词（跨表格复用）
            truncated = False
            char_count = 0
            # 每页所有表的首行，供下一页"表头在上一页"时做候选
            _heads_cache: dict[int, list[list[str]]] = {}
            for pno in range(limit):
                page = doc.load_page(pno)
                # 词级坐标整页取一次，所有表格共用（每页只调一次）
                try:
                    page_words = page.get_text("words")
                except Exception:
                    page_words = []
                # **旋转页面：词坐标与表格坐标不在同一坐标系里。**
                # `get_text("words")` 返回的是**未旋转**的 mediabox 坐标，
                # 而 `find_tables()` 返回的是**旋转后**的显示坐标。
                # 不转换的后果不是报错，是**整张表被静默丢弃**：
                # 教育部立项名单（166 页、全部 rotation=90）的词 y 值到 795，
                # 而页高只有 595，`_grid_from_words` 填出来的格子全是空或错位，
                # 于是 `len(grid[0]) < 4` 判定为"误识别"直接 continue，
                # 6 份 PDF 全部返回 0 张表 —— 数据一条都进不来。
                if page.rotation:
                    mat = page.rotation_matrix
                    page_words = [(*(mupdf.Rect(w[:4]) * mat), *w[4:])
                                  for w in page_words]
                try:
                    found = list(page.find_tables() or [])
                    if not found:                     # 无框线表格退回按文本对齐识别
                        found = list(page.find_tables(strategy="text") or [])
                    # 记下本页所有表的首行，下一页如果表头缺失会拿它当候选
                    try:
                        _heads_cache[pno] = [
                            [str(c).strip() for c in (t2.extract()[0] if t2.extract() else [])]
                            for t2 in found
                        ]
                    except Exception:
                        _heads_cache[pno] = []
                    for tb in found:
                        # 优先用词级坐标重建；失败才退回 extract()
                        try:
                            grid = _grid_from_words(page_words, tb) if page_words \
                                else tb.extract()
                        except Exception:
                            grid = tb.extract()
                        nrow, ncol = len(grid), len(grid[0])
                        # 形状就不像表（太窄/只有一行）→ 直接丢，也不提示，
                        # 这类多半是分栏正文或图注框，提示只会造成噪音。
                        if nrow < 2 or ncol < 4:
                            continue
                        # 原来的门槛是"至少 5 行"，本意是滤掉误识别，
                        # 但它会连**真的小表**一起吞掉：2025 教育部西藏项目名单
                        # 整份只有 1 条记录（表头 + 1 行），被这条规则丢掉后
                        # 文档静默变成 0 事实，报告里一个字都不提。
                        # 小表不能一概不要，改判"像不像表"：列够多、表头填满、
                        # 首行不是纯数字。判不过的记下来，事后要提示用户。
                        if nrow < 5:
                            head_filled = sum(1 for c in grid[0]
                                              if str(c or "").strip())
                            if (ncol < 5 or head_filled < ncol
                                    or not _looks_header_like(grid[0])):
                                dropped_tables.append((pno, nrow, ncol))
                                continue
                        # 表头不在网格里时，从表格上方的文本带补一行。
                        # 只在"第 0 行不像表头"时试，避免把已有表头的表覆盖掉。
                        try:
                            if page_words and not _looks_header_like(grid[0]):
                                hdr = _header_from_above(page_words, tb, grid)
                                # **`_header_from_bottom` 已停用**（2026-10-27）。
                                # 它修好了 3 张"表头在上一页"的表，却引入了更糟的问题：
                                # 把上一页的**数据行**当表头，列名变成
                                # `各152 四川合纵药 子公司名称的28,301,900 注册资本排行`
                                # —— 错的列名比没有列名更糟（图照样画，但每个数挂错名字）。
                                # 函数保留在文件里；要启用得先能分辨"这一行是表头还是数据"
                                # （表头不该含三位以上的数字串）。
                                # **几何失败后，让模型从上一页的候选表头里选。**
                                # 只做选择题（不能自己编列名），三道校验见函数注释。
                                if not hdr and pno > 0:
                                    hdr = _header_from_prev_by_llm(
                                        _heads_cache.get(pno - 1, []), grid, cfg)
                                if hdr:
                                    grid.insert(0, hdr)
                        except Exception:
                            pass
                        # 结构可疑 → 记下待重建，**收集完再并发调模型**。
                        # 为什么不在循环里直接调：16 次串行调用实测 +100 秒
                        # （78s → 179s），用户等不起。并发后压到 ~30 秒。
                        # 解决的是四个**结构问题**：表头不在网格里、合并单元格、
                        # 跨页续表、数字被拼碎 —— 靠加规则解决不了，
                        # 因为它们都需要"看懂这块版面在说什么"。
                        if (getattr(cfg.llm, "table_ready", False)
                                and _needs_llm_table(grid)):
                            from ..analyzers.llm_table import rows_from_words

                            body = rows_from_words(page_words, tb.bbox)
                            if body:
                                pending.append((len(table_grids), body))
                        fill = sum(1 for r in grid for c in r if str(c or "").strip())
                        if fill < 0.5 * (len(grid) * len(grid[0])):
                            continue
                        table_grids.append(
                            ([[(c or "").strip().replace("\n", " ") for c in row] for row in grid],
                             pno)
                        )
                except Exception:
                    pass
                data = page.get_text("dict")
                for block in data.get("blocks", []):
                    if block.get("type") != 0:  # 0=文本块，1=图片块
                        continue
                    for line in block.get("lines", []):
                        spans = [s for s in line.get("spans", []) if s.get("text", "").strip()]
                        if not spans:
                            continue
                        text = "".join(s["text"] for s in spans).strip()
                        size = round(max(s["size"] for s in spans), 1)
                        if not text:
                            continue
                        lines.append((text, size, pno))
                        char_count += len(text)
                if char_count > cfg.max_chars:
                    truncated = True
                    break
        finally:
            doc.close()

        # 表格结构重建：所有页扫完之后并发做，不在逐页循环里串行等模型。
        llm_tables = _rebuild_tables(pending, table_grids, cfg)

        if not lines:
            # 扫描件兜底：没有文本层时走 OCR。
            ocr_result = self._by_ocr(path, cfg)
            if ocr_result:
                lines, ocr_tables, ocr_note = ocr_result
                table_grids = ocr_tables          # OCR 路径没有 find_tables，用模型还原的
            else:
                return self._by_pypdf(path, cfg)
        else:
            ocr_note = ""

        warnings: list[str] = []
        if ocr_note:
            warnings.append(ocr_note)
        if truncated:
            warnings.append(f"正文超过 {cfg.max_chars} 字符上限，已截断前 {limit} 页内容参与分析")
        if limit < total_pages:
            warnings.append(f"PDF 共 {total_pages} 页，超过单文件 {cfg.max_pages} 页上限，仅解析前 {limit} 页")
        avg_per_page = char_count / max(1, limit)
        # OCR 路径不走主循环，`char_count` 还是 0 —— 不重新算就会在
        # "已完成 OCR"的同一份报告里再报一次"建议先做 OCR"（自相矛盾）。
        if ocr_note:
            avg_per_page = sum(len(t) for t, _, _ in lines) / max(1, len(lines))
        if avg_per_page < 30 and not ocr_note:
            warnings.append(
                "每页提取文字过少，这份 PDF 可能是扫描件（图片型），没有文本层，建议先做 OCR 再上传"
            )
        # 小表被判据挡下来的，必须让用户知道 —— 静默丢数据比报错危险得多。
        # 名单类文档尤其致命：整份可能就只有 1 条记录。
        if dropped_tables:
            pages_txt = "、".join(str(p + 1) for p, _, _ in dropped_tables[:6])
            more = " 等" if len(dropped_tables) > 6 else ""
            warnings.append(
                f"第 {pages_txt} 页{more}有 {len(dropped_tables)} 处表格结构不像表"
                f"（列太少或表头不完整），未计入明细；若原文确有表格，这部分数据不会出现在报告里"
            )

        blocks = self._assemble(lines, cfg)
        meta = {
            "pages": total_pages,
            "parsed_pages": limit,
            "title": (pages_meta.get("title") or "").strip(),
            "author": (pages_meta.get("author") or "").strip(),
            "producer": (pages_meta.get("producer") or "").strip(),
            "engine": "pymupdf",
            "tables": len(table_grids),
            # 审计：有几张表的结构是模型重建的。用户有权知道
            # "这份报告里的表格，哪些是人看的、哪些是模型看的"。
            "tables_by_llm": llm_tables,
            # 这份文档是不是走 OCR 读出来的。报告的建议文案据此调整 ——
            # 已经 OCR 过的文档不该再建议"先做 OCR"。
            "ocr": bool(ocr_note),
        }
        model = build_model(path.name, "pdf", blocks, meta=meta, warnings=warnings)
        model.tables = [TableBlock(rows=g, page=p) for g, p in table_grids]
        return model

    # ---------- pypdf 回退 ----------
    def _by_pypdf(self, path: Path, cfg: Config) -> DocumentModel:
        try:
            from pypdf import PdfReader
        except Exception as exc:  # pragma: no cover
            raise ExtractError("未安装 PDF 解析库", f"请执行 pip install pymupdf pypdf（{exc}）", "pdf")

        try:
            reader = PdfReader(str(path))
            if reader.is_encrypted:
                try:
                    reader.decrypt("")
                except Exception:
                    raise ExtractError(
                        "该 PDF 已加密，无法提取文本",
                        "请上传无打开密码的版本",
                        "pdf",
                    )
            total = len(reader.pages)
            limit = min(total, cfg.max_pages)
            blocks: list[tuple[str, int, str]] = []
            char_count = 0
            for pno in range(limit):
                text = reader.pages[pno].extract_text() or ""
                for para in re.split(r"\n{2,}", text):
                    cleaned = " ".join(l.strip() for l in para.split("\n") if l.strip())
                    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
                    if len(cleaned) < 2 or _PAGE_NUM.match(cleaned):
                        continue
                    blocks.append(("body", 0, cleaned))
                    char_count += len(cleaned)
                if char_count > cfg.max_chars:
                    break
        except ExtractError:
            raise
        except Exception as exc:
            raise ExtractError("PDF 解析失败：文件可能已损坏", f"底层错误：{exc}", "pdf")

        if char_count < cfg.min_text_chars:
            raise ExtractError(
                "未从 PDF 中提取到正文文本",
                "这通常是扫描件（图片型 PDF），没有文本层。请先做 OCR 再上传",
                "pdf",
            )
        meta = {"pages": total, "parsed_pages": limit, "engine": "pypdf"}
        return build_model(path.name, "pdf", blocks, meta=meta)

    # ---------- 行 → 段落 / 标题 ----------
    def _assemble(self, lines: list[tuple[str, float, int]], cfg: Config) -> list[tuple[str, int, str]]:
        body_size = Counter(size for _, size, _ in lines).most_common(1)[0][0]
        noise = self._detect_noise(lines)

        heading_sizes = sorted(
            {size for text, size, _ in lines if size > body_size * 1.08}, reverse=True
        )
        level_map = {}
        for i, size in enumerate(heading_sizes[:3]):
            level_map[size] = i + 1
        for size in heading_sizes[3:]:
            level_map[size] = 4

        blocks: list[tuple[str, int, str]] = []
        buf = {"text": "", "size": None, "page": -1}

        def flush() -> None:
            if buf["text"]:
                blocks.append(("body", 0, buf["text"]))
            buf["text"] = ""
            buf["size"] = None
            buf["page"] = -1

        for text, size, pno in lines:
            if _PAGE_NUM.match(text) or _norm_noise(text) in noise:
                flush()
                continue
            is_heading = (
                size in level_map
                and len(text) <= 40
                and not ends_sentence(text)
                and not _PAGE_NUM.match(text)
            )
            if is_heading:
                flush()
                blocks.append(("heading", level_map[size], text))
                continue
            if buf["text"]:
                same_size = buf["size"] is not None and abs(buf["size"] - size) < 0.6
                if not same_size or (buf["page"] != pno and ends_sentence(buf["text"])):
                    flush()
            if buf["text"]:
                prev, cur = buf["text"][-1], text[0]
                if prev.isascii() and prev.isalnum() and cur.isascii() and cur.isalnum():
                    buf["text"] += " "
                buf["text"] += text
            else:
                buf["text"] = text
            buf["size"] = size
            buf["page"] = pno
            if ends_sentence(text):
                flush()
        flush()
        return blocks

    def _detect_noise(self, lines: list[tuple[str, float, int]]) -> set[str]:
        """统计各页首行/末行，出现频次高的判为页眉页脚。"""
        by_page: dict[int, list[str]] = defaultdict(list)
        for text, _size, pno in lines:
            by_page[pno].append(text)
        if len(by_page) < 4:
            return set()
        edges: list[str] = []
        for lst in by_page.values():
            if not lst:
                continue
            edges.append(lst[0])
            if len(lst) > 1:
                edges.append(lst[-1])
        threshold = max(3, int(len(by_page) * 0.3))
        counter: Counter[str] = Counter()
        for e in edges:
            if len(e) <= HEADER_FOOTER_MAX_LEN:
                n = _norm_noise(e)
                if len(n) >= 2:
                    counter[n] += 1
        return {w for w, c in counter.items() if c >= threshold}
