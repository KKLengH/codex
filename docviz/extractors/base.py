"""提取层公共基类与文档模型装配逻辑。"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from ..config import Config
from ..models import Chapter, DocumentModel, Paragraph
from ..nlp.segment import clean_text

_PUNCT_END = re.compile(r"[。！？；…!?；:：”)]$")
_HEX_TITLE = re.compile(r"^<?([0-9A-Fa-f]{12,})>?$")


def clean_document_title(title: str, source_name: str = "") -> str:
    """把 PDF 元数据里的 GBK 十六进制文件名还原成可读标题。

    教育部名单 PDF 常把嵌入 Excel 名「立项名单（打印格式）.xlsx」存成
    `<C1A2CFEE...786C7378>`。这种标题没有业务含义，优先改用上传文件名。
    """
    raw = (title or "").strip()
    stem = Path(source_name or "").stem
    m = _HEX_TITLE.fullmatch(raw)
    if not m:
        inner = re.search(r"<([0-9A-Fa-f]{12,})>", raw)
        if inner and (raw == f"<{inner.group(1)}>" or _HEX_TITLE.fullmatch(raw.strip("<>"))):
            m = inner
    if not m:
        return raw or stem
    hexpart = m.group(1)
    if stem and re.search(r"[一-鿿A-Za-z]", stem) and not _HEX_TITLE.fullmatch(stem):
        return stem
    if len(hexpart) % 2 == 0:
        try:
            decoded = bytes.fromhex(hexpart).decode("gb18030").strip()
            decoded = Path(decoded).stem if re.search(r"\.(xlsx|xls|docx|doc|csv)$", decoded, re.I) else decoded
            if decoded:
                return decoded
        except Exception:
            pass
    return stem or raw


class ExtractError(Exception):
    """解析失败时抛出，带可直读的中文原因与处理建议。"""

    def __init__(self, message: str, hint: str = "", file_type: str = ""):
        self.message = message
        self.hint = hint
        self.file_type = file_type
        super().__init__(message)

    def to_dict(self) -> dict:
        return {"message": self.message, "hint": self.hint, "file_type": self.file_type}


class BaseExtractor:
    file_type: str = ""
    extensions: tuple[str, ...] = ()

    def extract(self, path: Path, cfg: Config) -> DocumentModel:
        raise NotImplementedError


def _doc_id(path: Path) -> str:
    h = hashlib.md5(str(path).encode("utf-8")).hexdigest()[:10]
    return f"{path.stem[:40]}-{h}"


def build_model(
    source_name: str,
    file_type: str,
    blocks: list[tuple[str, int, str]],
    meta: dict | None = None,
    warnings: list[str] | None = None,
) -> DocumentModel:
    """把 (kind, level, text) 序列装配成 DocumentModel，并推断章节结构。

    kind: heading | body | table | list | quote
    level: 标题层级（1-6），正文为 0
    """
    paragraphs: list[Paragraph] = []
    chapter_idx = -1
    chapter_levels: list[int] = []

    for kind, level, raw in blocks:
        text = clean_text(raw) if kind != "table" else raw.strip()
        if not text:
            continue
        if kind == "heading":
            text = re.sub(r"^#{1,6}\s*", "", text).strip()
            if not text:
                continue
            chapter_idx += 1
            chapter_levels.append(max(1, min(level or 1, 6)))
            paragraphs.append(Paragraph(text=text, chapter=chapter_idx, kind="heading"))
        else:
            paragraphs.append(
                Paragraph(text=text, chapter=max(chapter_idx, 0), kind=kind)
            )

    # 推断每章的段落区间：遇到层级 <= 自身的下一个标题即结束
    head_positions = [i for i, p in enumerate(paragraphs) if p.kind == "heading"]
    chapters: list[Chapter] = []
    for order, pos in enumerate(head_positions):
        level = chapter_levels[order]
        end = -1
        for nxt_order in range(order + 1, len(head_positions)):
            if chapter_levels[nxt_order] <= level:
                end = head_positions[nxt_order]
                break
        chapters.append(
            Chapter(
                index=order,
                level=level,
                title=paragraphs[pos].text,
                start_para=pos,
                end_para=end,
            )
        )

    model = DocumentModel(
        doc_id=_doc_id(Path(source_name)),
        source_name=source_name,
        file_type=file_type,
        title=meta.get("title") if meta else "",
        paragraphs=paragraphs,
        chapters=chapters,
        meta=meta or {},
        warnings=warnings or [],
    )
    if model.title:
        model.title = clean_document_title(model.title, source_name)
    if not model.title:
        model.title = clean_document_title(_guess_title(model), source_name)
    return model


def _guess_title(model: DocumentModel) -> str:
    for p in model.paragraphs:
        if p.kind == "heading":
            return p.text[:60]
    first = model.text().strip().split("\n", 1)[0]

    # **第一行是表头时不能用它当标题。**
    # 立项名单这类 PDF 没有标题页，第一行就是表格表头，抽出来是
    # `课题名称姓名工作单位项目类别所在学科批准号` —— 直接当标题，
    # 报告最顶上就是这一串字段名。
    # 判据：这一行里出现了 ≥3 个表格首行的单元格文本。
    if first and model.tables:
        head = [str(c).strip() for c in (model.tables[0].rows[0] if model.tables[0].rows else [])
                if str(c).strip()]
        hit = sum(1 for h in head if len(h) >= 2 and h in first)
        if hit >= 3:
            return Path(model.source_name).stem
    return (first[:60] or Path(model.source_name).stem)


def ends_sentence(text: str) -> bool:
    return bool(_PUNCT_END.search(text.rstrip()))


def truncate(text: str, limit: int) -> tuple[str, bool]:
    """按配置上限截断超长正文，返回 (文本, 是否截断)。"""
    if limit <= 0 or len(text) <= limit:
        return text, False
    return text[:limit], True
