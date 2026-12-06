"""统一数据模型：所有解析器都产出 DocumentModel，后续分析只认这一种结构。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Chapter:
    index: int
    level: int          # 1 为一级标题
    title: str
    start_para: int     # 起始段落下标（含）
    end_para: int       # 结束段落下标（不含），-1 表示到结尾


@dataclass
class Paragraph:
    text: str
    chapter: int = 0    # 所属章节下标，无标题时为 0（"正文"）
    kind: str = "body"  # body | heading | table | list | quote


@dataclass
class TableBlock:
    """文档中的表格：保留行列结构，供事实层做记录抽取。"""

    rows: list[list[str]] = field(default_factory=list)
    chapter: int = 0
    caption: str = ""
    page: int = -1       # 源页号（PDF 才有）。跨页续表识别要用它 ——
                         # 同一张财务表被切到两页时，第二页往往没有表头，
                         # 不合并就会变成两张"表头缺失"的碎片表。
    merged_from: int = 0  # 由几张原表合并而来（0/1 = 未合并）


@dataclass
class DocumentModel:
    doc_id: str = ""
    source_name: str = ""
    file_type: str = ""          # pdf | docx | md
    title: str = ""
    paragraphs: list[Paragraph] = field(default_factory=list)
    chapters: list[Chapter] = field(default_factory=list)
    tables: list[TableBlock] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    # ---- 派生视图 ----
    @property
    def body_paragraphs(self) -> list[Paragraph]:
        return [p for p in self.paragraphs if p.kind != "heading"]

    def text(self) -> str:
        return "\n".join(p.text for p in self.body_paragraphs)

    def full_text(self) -> str:
        return "\n".join(p.text for p in self.paragraphs)

    def chapter_texts(self) -> list[tuple[str, str]]:
        """返回 [(章节标题, 该章节正文)]，无标题时整体作为"正文"。

        只统计"直属"段落：子章节的正文不算进父章节，避免父子章节重复计数。
        直属内容为空的章节（纯粹的父级标题）会被跳过。
        """
        if not self.chapters:
            return [("正文", self.text())]
        out = []
        for ch in self.chapters:
            seg = [
                p.text
                for i, p in enumerate(self.paragraphs)
                if p.chapter == ch.index and p.kind != "heading"
            ]
            text = "\n".join(seg).strip()
            if text:
                out.append((ch.title or "未命名章节", text))
        return out

    def chapter_labels(self) -> list[str]:
        return [c.title for c in self.chapters] or ["正文"]

    def para_lengths_by_chapter(self) -> list[tuple[str, int]]:
        return [(t, len(txt)) for t, txt in self.chapter_texts()]
