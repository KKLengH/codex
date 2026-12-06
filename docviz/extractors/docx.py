"""Word(.docx) 提取：按 XML 顺序遍历段落与表格，保留标题层级。"""

from __future__ import annotations

import re
from pathlib import Path

from ..config import Config
from ..models import DocumentModel, TableBlock
from .base import BaseExtractor, ExtractError, build_model

_HEADING = re.compile(r"^(?:heading|标题)\s*(\d+)", re.I)
_NUM_HEADING = re.compile(r"^(\d+)$")


def _iter_block_items(document):
    """按文档真实顺序产出段落与表格（python-docx 默认分开遍历会打乱顺序）。"""
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    body = document.element.body
    for child in body.iterchildren():
        tag = child.tag.split("}")[-1]
        if tag == "p":
            yield Paragraph(child, document)
        elif tag == "tbl":
            yield Table(child, document)


class DocxExtractor(BaseExtractor):
    file_type = "docx"
    extensions = (".docx",)

    def extract(self, path: Path, cfg: Config) -> DocumentModel:
        try:
            from docx import Document
        except Exception as exc:  # pragma: no cover
            raise ExtractError("未安装 Word 解析库", f"请执行 pip install python-docx（{exc}）", "docx")

        try:
            doc = Document(str(path))
        except Exception as exc:
            raise ExtractError(
                "Word 文件解析失败，文件可能已损坏或不是 .docx",
                f"底层错误：{exc}。若是旧版 .doc，请先用 Word 另存为 .docx",
                "docx",
            )

        blocks: list[tuple[str, int, str]] = []
        char_count = 0
        tables = 0
        table_blocks: list[list[list[str]]] = []
        try:
            for item in _iter_block_items(doc):
                if item.__class__.__name__ == "Table":
                    rows = []
                    grid: list[list[str]] = []
                    for row in item.rows:
                        cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                        if any(cells):
                            grid.append(cells)
                        line = " | ".join(c for c in cells if c)
                        if line.strip(" |"):
                            rows.append(line)
                    if rows:
                        tables += 1
                        if len(grid) >= 2:
                            table_blocks.append(grid)
                        text = "\n".join(rows)
                        blocks.append(("table", 0, text))
                        char_count += len(text)
                    continue

                text = item.text.strip()
                if not text:
                    continue
                style_name = ""
                try:
                    style_name = item.style.name or ""
                except Exception:
                    style_name = ""
                level = self._heading_level(style_name)
                if level:
                    blocks.append(("heading", level, text))
                else:
                    blocks.append(("body", 0, text))
                char_count += len(text)
                if char_count > cfg.max_chars:
                    break
        except Exception as exc:
            raise ExtractError("Word 正文读取异常", f"底层错误：{exc}", "docx")

        if char_count < cfg.min_text_chars:
            raise ExtractError(
                "Word 文档中未提取到正文文本",
                "可能是空白文档，或正文全部在文本框/图片中（python-docx 读不到这两类内容）",
                "docx",
            )

        props = {}
        try:
            cp = doc.core_properties
            props = {
                "author": cp.author or "",
                "created": str(cp.created) if cp.created else "",
                "modified": str(cp.modified) if cp.modified else "",
                "title": cp.title or "",
            }
        except Exception:
            props = {}
        props.update({"tables": tables, "engine": "python-docx"})
        model = build_model(path.name, "docx", blocks, meta=props)
        model.tables = [TableBlock(rows=g) for g in table_blocks]
        return model

    @staticmethod
    def _heading_level(style_name: str) -> int:
        if not style_name:
            return 0
        low = style_name.lower()
        if low == "title":
            return 1
        if low == "subtitle":
            return 2
        m = _HEADING.match(style_name) or _HEADING.match(low)
        if m:
            return max(1, min(int(m.group(1)), 6))
        m2 = _NUM_HEADING.match(style_name)
        if m2:
            return max(1, min(int(m2.group(1)), 6))
        return 0
