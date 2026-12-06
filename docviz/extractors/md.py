"""Markdown 提取：剥离标记语法，保留标题层级与结构。"""

from __future__ import annotations

import re
from pathlib import Path

from ..config import Config
from ..models import DocumentModel, TableBlock
from .base import BaseExtractor, ExtractError, build_model

_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_HRULE = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
_LIST = re.compile(r"^\s{0,3}(?:[-*+]|\d+[.)])\s+(.*)$")
_QUOTE = re.compile(r"^\s{0,3}>\s?(.*)$")
_TABLE_ROW = re.compile(r"^\s{0,3}\|.*\|\s*$")
_TABLE_SEP = re.compile(r"^\s{0,3}\|?[\s:\-|]+\|[\s:\-|]*$")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_HTML_TAG = re.compile(r"<[^>]+>")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_EMPHASIS = re.compile(r"(\*\*|__|\*|_|~~)")
_INLINE_CODE = re.compile(r"`([^`]+)`")
_FRONT_MATTER = re.compile(r"\A\s*---\s*\n.*?\n\s*---\s*\n", re.S)


class MarkdownExtractor(BaseExtractor):
    file_type = "md"
    extensions = (".md", ".markdown", ".mdown", ".mkd")

    def extract(self, path: Path, cfg: Config) -> DocumentModel:
        raw = self._read(path)
        if not raw.strip():
            raise ExtractError("Markdown 文件为空", "请确认文件内容是否已保存", "md")
        self._tables = []
        blocks = self.parse(raw, cfg)
        char_count = sum(len(t) for _, _, t in blocks)
        if char_count < cfg.min_text_chars:
            raise ExtractError("Markdown 中未提取到正文文本", "文件可能只有 front matter 或图片引用", "md")
        meta = {"engine": "markdown-parser", "lines": raw.count("\n") + 1,
                "tables": len(self._tables)}
        model = build_model(path.name, "md", blocks, meta=meta)
        model.tables = [TableBlock(rows=r) for r in self._tables if len(r) >= 2]
        return model

    @staticmethod
    def _read(path: Path) -> str:
        data = path.read_bytes()
        for enc in ("utf-8", "utf-8-sig", "gbk", "gb18030", "latin-1"):
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                continue
        return data.decode("utf-8", errors="ignore")

    def parse(self, raw: str, cfg: Config) -> list[tuple[str, int, str]]:
        text = _FRONT_MATTER.sub("", raw)
        text = _HTML_COMMENT.sub("", text)

        blocks: list[tuple[str, int, str]] = []
        buf: list[str] = []
        in_fence = False
        code_buf: list[str] = []
        para_kind = "body"
        table_buf: list[list[str]] = []

        def flush_table() -> None:
            nonlocal table_buf
            if len(table_buf) >= 2:
                self._tables.append(table_buf)
            table_buf = []

        def flush() -> None:
            nonlocal buf, para_kind
            if buf:
                joined = " ".join(x for x in buf if x).strip()
                if joined:
                    blocks.append((para_kind, 0, joined))
            buf = []
            para_kind = "body"

        for line in text.split("\n"):
            fence = _FENCE.match(line)
            if fence:
                if not in_fence:
                    flush(); flush_table()
                    in_fence = True
                    code_buf = []
                    continue
                in_fence = False
                if cfg.keep_code_blocks and code_buf:
                    blocks.append(("body", 0, "\n".join(code_buf)))
                code_buf = []
                continue
            if in_fence:
                code_buf.append(line)
                continue

            if _HRULE.match(line) or not line.strip():
                flush(); flush_table()
                continue

            m = _HEADING.match(line)
            if m:
                flush(); flush_table()
                level = len(m.group(1))
                blocks.append(("heading", level, self._clean_inline(m.group(2))))
                continue

            if _TABLE_SEP.match(line):
                continue
            if _TABLE_ROW.match(line):
                # **不能丢掉空单元格**。`|  | 丈夫 | 胡永彬 |` 里的空单元格是
                # 合并单元格（rowspan）在 Markdown 里的写法；过滤掉它会让**这一行
                # 之后的所有列左移一格**，于是每个数都挂着错的列名 —— 而图仍然
                # 画得出来，肉眼完全看不出异常。实测：保障房公示表 42 行里
                # 只有 18 行是第一行，`姓名` 列被身份证号占据、`序号` 列装着
                # 「丈夫/儿子」，主体全被拼成「本人申请家庭人口」。
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                if any(cells):
                    flush()
                    table_buf.append([self._clean_inline(c) for c in cells])
                    # 但**正文文本**里仍然只拼非空单元格：这段文字是给分词、
                    # 关键词、文本原生记录集用的，留一串空槽只会多出 `|  |` 噪声。
                    # 网格（table_buf）要保真，文本（blocks）要干净，两者分开。
                    blocks.append(("table", 0, " | ".join(
                        self._clean_inline(c) for c in cells if c)))
                continue
            flush_table()

            q = _QUOTE.match(line)
            if q:
                para_kind = para_kind if para_kind == "quote" else "quote"
                buf.append(self._clean_inline(q.group(1)))
                continue

            li = _LIST.match(line)
            if li and para_kind in ("body", "list"):
                para_kind = "list"
                buf.append(self._clean_inline(li.group(1)))
                continue

            if para_kind == "quote" or para_kind == "list":
                flush()
            buf.append(self._clean_inline(line))
        flush(); flush_table()
        return blocks

    @staticmethod
    def _clean_inline(text: str) -> str:
        text = _IMAGE.sub("", text)
        text = _LINK.sub(r"\1", text)
        text = _INLINE_CODE.sub(r"\1", text)
        text = _EMPHASIS.sub("", text)
        text = _HTML_TAG.sub("", text)
        return re.sub(r"\s{2,}", " ", text).strip()
