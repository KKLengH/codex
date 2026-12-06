"""扫描件 OCR：图片型 PDF 没有文本层，`get_text()` 返回空或极少字符。

## 为什么单独一层

`extractors/pdf.py` 假设"PDF 有文本层"。扫描件打破这个假设：
`get_text()` 拿到的是空串，`find_tables` 找不到表，整份文档在提取层就废了。

实测 186 页半年报这种原生 PDF 一切正常，但一张扫描的合同/发票/公文
会让整个流程输出"未识别到可分析内容" —— 用户拿到的是一份空报告。

## 分工

* **检测**：前几页文本总量 < 100 字 + 有图片 → 判为扫描件；
* **识别**：RapidOCR（onnxruntime 后端，中文准、体积小、纯 Python 好打包）；
* **回退**：OCR 不可用（没装库）时**明确报错**，而不是静默输出空报告。

## 成本闸门

OCR 很慢（每页 2–5 秒）。186 页 = 10 分钟以上，用户等不起。
默认只 OCR 前 `max_pages` 页（30 页），并在 warning 里说明"只处理了前 N 页"。
"""

from __future__ import annotations

import re

_MAX_CHARS_PER_PAGE = 20      # 单页文本少于这个字符数，认为这一页没有文本层
_SAMPLE_PAGES = 5             # 用前几页判断是否扫描件


def is_scanned(doc, sample_pages: int = _SAMPLE_PAGES) -> bool:
    """这份 PDF 是不是扫描件（没有文本层）。

    判据两条同时成立：

      ① 前 `sample_pages` 页的文本总量 < 100 字（原生 PDF 一页就有几百字）；
      ② 至少有一页含图片（纯空白页不算扫描件）。

    只看 ① 会把"空文档"误判成扫描件；只看 ② 会把"图文混排的正常 PDF"误判。
    """
    try:
        n = min(sample_pages, doc.page_count)
    except Exception:
        return False
    chars = 0
    has_img = False
    for i in range(n):
        try:
            page = doc.load_page(i)
            chars += len((page.get_text() or "").strip())
            if not has_img and page.get_images():
                has_img = True
        except Exception:
            continue
    return chars < 100 and has_img


def ocr_available() -> bool:
    try:
        from rapidocr_onnxruntime import RapidOCR  # noqa: F401
        return True
    except Exception:
        return False


_ENGINE = None


def _engine():
    global _ENGINE
    if _ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR
        _ENGINE = RapidOCR()
    return _ENGINE


def ocr_page(doc, pno: int, dpi: int = 200) -> str:
    """对一页做 OCR，返回按视觉行拼好的文本。

    `dpi=200` 是准确率与速度的平衡点：150 以下小字识别率明显下降，
    300 以上耗时翻倍而准确率提升有限（实测公文类扫描件）。
    """
    try:
        import numpy as np
        from PIL import Image
    except ImportError:
        return ""
    page = doc.load_page(pno)
    pix = page.get_pixmap(dpi=dpi)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    res, _ = _engine()(np.array(img))
    if not res:
        return ""
    # `res` 形如 [[box, text, score], ...]，box 是四个角点
    items = []
    for box, text, _score in res:
        if not text or not str(text).strip():
            continue
        ys = [p[1] for p in box]
        xs = [p[0] for p in box]
        items.append(((min(ys) + max(ys)) / 2, min(xs), str(text).strip()))
    items.sort(key=lambda x: (x[0], x[1]))
    # 按 y 聚类成行（同一行 y 差 < 12px @200dpi）
    lines: list[list] = []
    for yc, x, t in items:
        if lines and abs(lines[-1][0] - yc) < 12:
            lines[-1][1].append((x, t))
        else:
            lines.append([yc, [(x, t)]])
    out = []
    for _, parts in lines:
        parts.sort(key=lambda p: p[0])
        out.append(" ".join(t for _, t in parts))
    return "\n".join(out)


def ocr_document(doc, max_pages: int = 30, dpi: int = 200) -> tuple[list[str], int]:
    """对整份文档做 OCR，返回 (每页文本, 实际处理的页数)。"""
    n = min(max_pages, doc.page_count)
    pages: list[str] = []
    for i in range(n):
        try:
            pages.append(ocr_page(doc, i, dpi))
        except Exception:
            pages.append("")
    return pages, n

# ---------------------------------------------------------------- 表格结构还原

def ocr_page_blocks(doc, pno: int, dpi: int = 200) -> list[dict]:
    """对一页做 OCR，**保留每个文本块的坐标**。

    ⚠️ **仅用于诊断，不要用它还原表格**。RapidOCR 的 `box` 是**整行**的外接矩形，
    不是单元格的 —— 实测某页 58 行里 36 行只有 1 个块（62%），
    拿它做列聚类永远得到 1 列。表格还原已改走"行文本 + 大模型"（见 `_by_ocr`）。

    这是"表格结构还原"的基础：`ocr_page` 只返回拼好的文本，
    行列关系在拼接时就丢了。要还原表格，必须拿到 `box` 坐标。
    """
    try:
        import numpy as np
        from PIL import Image
    except ImportError:
        return []
    page = doc.load_page(pno)
    pix = page.get_pixmap(dpi=dpi)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    res, _ = _engine()(np.array(img))
    out: list[dict] = []
    for box, text, score in (res or []):
        if not text or not str(text).strip():
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        out.append({
            "text": str(text).strip(),
            "x0": float(min(xs)), "x1": float(max(xs)),
            "y0": float(min(ys)), "y1": float(max(ys)),
            "score": float(score),
        })
    return out


def blocks_to_grid(blocks: list[dict], y_tol: float = 12.0,
                   min_cols: int = 3, min_rows: int = 3) -> list[list[str]] | None:
    """把带坐标的文本块还原成表格网格。识别不出返回 None。

    ⚠️ **已验证不可行，保留作记录**（2026-10-27）。原因见 `ocr_page_blocks`：
    文本块是整行的，列数众数恒为 1，永远过不了 `min_cols`。
    真要几何分列，需要 PaddleOCR PP-Structure 那种单元格级检测。
    现在的表格还原走 `_by_ocr` 里的"行文本 + `parse_table`"。

    **判据只有三条，都不依赖内容**（和 `vlayout.py` 的思路一致）：

      ① 行数 ≥ `min_rows`、列数 ≥ `min_cols`；
      ② 列数取**众数**（出现 ≥60% 的行），列数拼不齐的行直接丢弃；
      ③ 列数不足 `min_cols` 就判定"这不是表格"，交给段落通道。

    **宁可不出这张表，也不要出一张列错位的表** —— 错位的表格图照样画得出来，
    只是每个数挂错名字，比没有更糟（PDF 表头那次已经吃过一次亏）。
    """
    if len(blocks) < min_rows * min_cols:
        return None
    rows: list[list] = []          # [[y_center, [block, ...]], ...]
    for b in sorted(blocks, key=lambda x: (x["y0"], x["x0"])):
        yc = (b["y0"] + b["y1"]) / 2
        if rows and abs(rows[-1][0] - yc) < y_tol:
            rows[-1][1].append(b)
        else:
            rows.append([yc, [b]])
    if len(rows) < min_rows:
        return None
    for r in rows:
        r[1].sort(key=lambda b: b["x0"])
    from collections import Counter
    counts = Counter(len(r[1]) for r in rows)
    ncols, freq = counts.most_common(1)[0]
    if ncols < min_cols or freq / len(rows) < 0.6:
        return None
    grid = [["" for _ in range(ncols)] for _ in rows]
    for i, (_, cells) in enumerate(rows):
        if len(cells) != ncols:
            continue                     # 跨行/跨列的行先丢弃，不做猜测性合并
        for j, b in enumerate(cells):
            grid[i][j] = b["text"]
    # 去掉全空行
    grid = [r for r in grid if any(c.strip() for c in r)]
    return grid if len(grid) >= min_rows else None
