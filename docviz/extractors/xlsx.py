"""Excel 提取：一张工作表 → 一张表格记录集。

**Excel 和 PDF 是两类问题，不要用同一套思路。**
PDF 要从坐标反推行列（`find_tables` + `words` 填格），Excel 本来就带着行列、
类型和合并区间。所以这里不做版面分析，只做三件真正影响结论质量的事：

① **单元格值规范化**：日期、百分比、大数。Excel 把 15% 存成 0.15，
   直接输出会让数值少两个数量级 —— 数对了、量级全错，比漏抽更隐蔽。
② **合并单元格填充**：只有左上角有值，纵向合并的类别列不填，第 2、3 行就丢分类。
③ **一张工作表 → 一张表**，空行分隔的多段分开建表。

表头识别、多行表头合并、单位继承这些判据在 `tabular.py`，与 CSV 共用一份 ——
同一组判断写两遍一定会漂移。
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

from ..config import Config
from ..models import DocumentModel, TableBlock
from .base import BaseExtractor, ExtractError, build_model
from .tabular import build_table, segments, trim_empty_cols

_MAX_CELL = 200            # 单格最多保留多少字（防止一格塞进整段话）
_MAX_ROWS = 5000           # 单表最多读多少行（有人的 Excel 因整列设格式而"有 104 万行"）
_MAX_COLS = 200


def _fmt_cell(value, number_format: str) -> str:
    """把一个单元格变成**可以直接参与统计**的字符串。

    这里每一个分支都对应一种"看起来没问题、其实量级或类型错了"的形态。
    """
    if value is None:
        return ""
    # bool 必须在 int 之前判：Python 里 True 是 int 的子类
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, dt.datetime):
        if (value.hour, value.minute, value.second) == (0, 0, 0):
            return value.strftime("%Y-%m-%d")
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, dt.date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, (int, float)):
        nf = number_format or ""
        if "%" in nf:
            # **Excel 的百分比是小数**：0.15 + 格式 `0.0%` 才是 15%。
            # 不乘 100 的话，报告里会出现"增长 0.15%"而原文写的是 15%。
            return f"{value * 100:.10g}%"
        if isinstance(value, float):
            # 抹掉浮点尾数：`39288.2 * 1e8` 会得到 3928819999999.9995
            value = float(f"{value:.10g}")
        return str(value)
    text = str(value)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:_MAX_CELL]


def _read_grid(ws) -> tuple[list[list[str]], list[list[str]], bool]:
    """读一张工作表，返回 (原样网格, 合并填充后网格, 是否被截断)。

    两份网格是必须的：
    * **原样网格**用来判断"这一行是不是标题"——合并单元格在 openpyxl 里
      只有左上角有值，其余是 None。标题行（`2026年半年度报告` 横跨 8 列）
      在原样网格里只有 1 个非空格，填充后却有 8 个，判据会完全反过来。
    * **填充网格**才是数据：纵向合并的类别列（`华东地区` 跨 3 行）如果不填充，
      第 2、3 行就丢了分类 —— 和 Markdown 里 rowspan 留空格是同一件事，
      只不过这里正确的做法是**填**，那边是**留空**。
    """
    max_row = min(int(ws.max_row or 0), _MAX_ROWS)
    max_col = min(int(ws.max_column or 0), _MAX_COLS)
    if max_row <= 0 or max_col <= 0:
        return [], [], False
    truncated = int(ws.max_row or 0) > _MAX_ROWS or int(ws.max_column or 0) > _MAX_COLS

    raw = [["" for _ in range(max_col)] for _ in range(max_row)]
    for row in ws.iter_rows(min_row=1, max_row=max_row, max_col=max_col):
        for cell in row:
            raw[cell.row - 1][cell.column - 1] = _fmt_cell(cell.value, cell.number_format)

    filled = [r[:] for r in raw]
    for rng in ws.merged_cells.ranges:
        r0, c0 = rng.min_row - 1, rng.min_col - 1
        if not (0 <= r0 < max_row and 0 <= c0 < max_col):
            continue
        v = raw[r0][c0]
        if not v:
            continue
        for r in range(rng.min_row - 1, min(rng.max_row, max_row)):
            for c in range(rng.min_col - 1, min(rng.max_col, max_col)):
                filled[r][c] = v
    return raw, filled, truncated


class XlsxExtractor(BaseExtractor):
    file_type = "xlsx"
    extensions = (".xlsx", ".xlsm")

    def extract(self, path: Path, cfg: Config) -> DocumentModel:
        try:
            import openpyxl
        except ImportError:      # pragma: no cover - 打包时才会缺
            raise ExtractError(
                "未安装 Excel 解析组件",
                "请执行 pip install openpyxl 后再试；或把表格另存为 PDF / Markdown",
                "xlsx",
            )
        try:
            # data_only=True 读的是**缓存的计算结果**，不是公式本身。
            wb = openpyxl.load_workbook(path, data_only=True)
        except Exception as exc:
            raise ExtractError(
                "这个 Excel 打不开",
                f"文件可能已损坏或被加密。底层错误：{exc}",
                "xlsx",
            )

        blocks: list[tuple[str, int, str]] = []
        tables: list[TableBlock] = []
        warnings: list[str] = []
        skipped: list[str] = []
        empty_sheets: list[str] = []
        truncated_sheets: list[str] = []
        sheet_count = 0

        try:
            sheet_count = len(wb.sheetnames)
            for ws in wb.worksheets:
                if getattr(ws, "sheet_state", "visible") != "visible":
                    skipped.append(ws.title)
                    continue
                raw, filled, truncated = _read_grid(ws)
                raw = trim_empty_cols(raw)
                filled = trim_empty_cols(filled)
                if not raw:
                    empty_sheets.append(ws.title)
                    continue
                if truncated:
                    truncated_sheets.append(ws.title)
                if any(c.strip() for c in raw[0]):
                    blocks.append(("heading", 1, ws.title))
                made = 0
                for seg in segments(raw):
                    grid, titles = build_table(
                        [raw[i] for i in seg], [filled[i] for i in seg])
                    if not grid:
                        continue
                    # 标题行（"单位：万元"）也进正文：关键词和主题分布能看见它
                    for t in titles:
                        if t:
                            blocks.append(("body", 0, t))
                    for row in grid:
                        # 正文里只拼非空格：这段文字给分词/关键词/句子画像用，
                        # 留一串空槽只会多出噪声。网格本身（TableBlock）保持原样。
                        blocks.append(("table", 0, " | ".join(c for c in row if c.strip())))
                    caption = ws.title if made == 0 else f"{ws.title}（第 {made + 1} 段）"
                    tables.append(TableBlock(rows=grid, caption=caption))
                    made += 1
                if not made:
                    empty_sheets.append(ws.title)
        finally:
            wb.close()

        if not tables:
            # 区分"空表"和"只有公式没算过"：后者用户改一下就能用，值得单独说
            if self._has_formula(path):
                raise ExtractError(
                    "这份 Excel 里只有公式，没有计算结果",
                    "工具读到的是公式本身（如 =SUM(B2:B5)），不是数值。"
                    "请用 Excel / WPS 打开文件、保存一次后再上传",
                    "xlsx",
                )
            raise ExtractError(
                "这份 Excel 里没有可分析的表格",
                "工作表为空，或每张表都少于 2 行。请确认数据是否在可见工作表里",
                "xlsx",
            )

        if skipped:
            warnings.append(
                f"已跳过 {len(skipped)} 张隐藏工作表（{'、'.join(skipped[:5])}"
                f"{'…' if len(skipped) > 5 else ''}）—— 隐藏表通常不是正文"
            )
        if truncated_sheets:
            warnings.append(
                f"工作表 {'、'.join(truncated_sheets[:3])} 超过 {_MAX_ROWS} 行 / "
                f"{_MAX_COLS} 列，只分析了前面部分"
            )
        if empty_sheets:
            warnings.append(
                f"有 {len(empty_sheets)} 张工作表没有可用表格，已跳过："
                f"{'、'.join(empty_sheets[:5])}"
            )

        meta = {
            "engine": "openpyxl",
            "sheets": sheet_count,
            "tables": len(tables),
            # **正文是从表格拼出来的**，事实层据此跳过正文通道：
            # 否则会把同一批数字再"从句子抽一遍"，列名全靠猜，指标名全错。
            "text_from_tables": True,
        }
        model = build_model(path.name, "xlsx", blocks, meta=meta, warnings=warnings)
        model.tables = tables
        return model

    @staticmethod
    def _has_formula(path: Path) -> bool:
        """文件里有没有公式。只在"一张表都没读出来"时才调用，所以慢一点无妨。"""
        try:
            import openpyxl
            wb = openpyxl.load_workbook(path, data_only=False, read_only=True)
        except Exception:
            return False
        try:
            for ws in wb.worksheets:
                for row in ws.iter_rows(values_only=True):
                    for v in row:
                        if isinstance(v, str) and v.startswith("="):
                            return True
        except Exception:
            return False
        finally:
            try:
                wb.close()
            except Exception:
                pass
        return False
