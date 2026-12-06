"""CSV / TSV 提取：一个文件 → 一张（或几段）表格记录集。

和 Excel 共用 `tabular.py` 的表头判据，但**多两件 CSV 特有的事**：

① **编码**。中文 CSV 绝大多数是 GBK（Excel 默认「CSV（逗号分隔）」导出就是 GBK），
   直接按 UTF-8 读会整篇乱码 —— 而乱码不会报错，只会让所有列名变成问号，
   图照样画得出来。所以按 utf-8-sig → utf-8 → gb18030 → big5 依次试。
② **分隔符**。逗号、分号、制表符、竖线都常见；欧洲区域设置下 Excel 用分号，
   因为逗号是小数点。不识别就会把整行读成一列。

其余（多行表头、单位继承、空行分段）与 Excel 完全同一套代码。
"""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path

from ..config import Config
from ..models import DocumentModel, TableBlock
from .base import BaseExtractor, ExtractError, build_model
from .tabular import build_table, segments, trim_empty_cols

_MAX_CELL = 200
_MAX_ROWS = 20000          # CSV 可能是数据集，比 Excel 放宽；仍要有上限
_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "big5", "latin-1")
_SEP_HINT = re.compile(r"^\s*sep\s*=\s*(.)\s*$", re.I)


def _decode(data: bytes) -> tuple[str, str]:
    """按常见编码依次试，返回 (文本, 编码名)。

    顺序不能反：utf-8 必须最先（它失败会抛异常，很好判断），
    gb18030 几乎不会失败（它是 GBK 的超集），所以放在 big5 前面。
    latin-1 是最后的兜底 —— 它永远不失败，但读出来是乱码，只保证不崩。
    """
    for enc in _ENCODINGS:
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="ignore"), "utf-8(忽略错误)"


def _sniff_delimiter(sample: str, suffix: str) -> str:
    """判断分隔符。`.tsv` 直接给制表符，其余先看 Excel 的 `sep=` 提示行。"""
    if suffix in (".tsv", ".tab"):
        return "\t"
    first = sample.split("\n", 1)[0]
    m = _SEP_HINT.match(first)
    if m:
        return m.group(1)
    try:
        # Sniffer 只看前 8KB，够判断；失败（单列文件）就退回计数
        return csv.Sniffer().sniff(sample[:8192], delimiters=",;\t|").delimiter
    except Exception:
        pass
    counts = {d: first.count(d) for d in (",", ";", "\t", "|")}
    best = max(counts, key=counts.get)
    return best if counts[best] > 0 else ","


class CsvExtractor(BaseExtractor):
    file_type = "csv"
    extensions = (".csv", ".tsv", ".tab")

    def extract(self, path: Path, cfg: Config) -> DocumentModel:
        data = path.read_bytes()
        if not data.strip():
            raise ExtractError("CSV 文件是空的", "请确认文件内容是否已保存", "csv")
        text, enc = _decode(data)
        suffix = path.suffix.lower()
        delim = _sniff_delimiter(text, suffix)

        # Excel 存的 `sep=;` 提示行不是数据，要吃掉
        lines = text.splitlines()
        if lines and _SEP_HINT.match(lines[0]):
            lines = lines[1:]
        reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=delim)

        rows: list[list[str]] = []
        truncated = False
        for i, row in enumerate(reader):
            if i >= _MAX_ROWS:
                truncated = True
                break
            cells = [re.sub(r"\s+", " ", c).strip()[:_MAX_CELL] for c in row]
            rows.append(cells)
        rows = trim_empty_cols(rows)
        if not rows:
            raise ExtractError("CSV 里没有可分析的表格", "文件只有空行", "csv")

        width = max(len(r) for r in rows)
        if width < 2:
            raise ExtractError(
                "这个 CSV 只有一列，不是表格",
                f"分隔符识别为「{delim}」，但每行只切出一列。"
                "请确认文件确实是用逗号 / 制表符分隔的表格；"
                "如果只是纯文本，请改名为 .txt 或 .md 再上传",
                "csv",
            )

        tables: list[TableBlock] = []
        blocks: list[tuple[str, int, str]] = []
        stem = path.stem
        blocks.append(("heading", 1, stem))
        made = 0
        for seg in segments(rows):
            grid, titles = build_table([rows[i] for i in seg])
            if not grid:
                continue
            for t in titles:
                if t:
                    blocks.append(("body", 0, t))
            for row in grid:
                blocks.append(("table", 0, " | ".join(c for c in row if c.strip())))
            caption = stem if made == 0 else f"{stem}（第 {made + 1} 段）"
            tables.append(TableBlock(rows=grid, caption=caption))
            made += 1

        if not tables:
            raise ExtractError(
                "这个 CSV 里没有可分析的表格",
                "每段都少于 2 行或少于 2 列。请确认数据是否完整",
                "csv",
            )

        warnings: list[str] = []
        if truncated:
            warnings.append(f"文件超过 {_MAX_ROWS} 行，只分析了前面部分")
        if enc not in ("utf-8", "utf-8-sig"):
            # 不是错误，但要留痕：GBK 的 CSV 在某些编辑器里打开是乱码，
            # 用户可能以为工具读错了。
            warnings.append(f"文件按 {enc} 解码（非 UTF-8），若列名出现乱码请另存为 UTF-8 后重试")
        if delim != ",":
            warnings.append(f"分隔符识别为「{delim if delim != chr(9) else '制表符'}」")

        meta = {
            "engine": "csv",
            "sheets": 1,
            "tables": len(tables),
            "encoding": enc,
            "delimiter": delim,
            "table_kind": "文件",
            # 与 Excel 同理：正文是表格拼出来的，事实层跳过正文通道。
            "text_from_tables": True,
        }
        model = build_model(path.name, "csv", blocks, meta=meta, warnings=warnings)
        model.tables = tables
        return model
