"""格式识别与提取路由：按文件头（魔数）判断真实格式，不以扩展名盲信。"""

from __future__ import annotations

import zipfile
from pathlib import Path

from ..config import Config
from ..models import DocumentModel
from .base import BaseExtractor, ExtractError
from .csv import CsvExtractor
from .docx import DocxExtractor
from .md import MarkdownExtractor
from .pdf import PDFExtractor
from .xlsx import XlsxExtractor

_EXTRACTORS: list[BaseExtractor] = [
    PDFExtractor(), DocxExtractor(), XlsxExtractor(), CsvExtractor(),
    MarkdownExtractor(),
]
_EXT_MAP = {ext: e for e in _EXTRACTORS for ext in e.extensions}


def sniff_format(path: Path) -> str:
    try:
        head = path.open("rb").read(8)
    except OSError as exc:
        raise ExtractError("文件无法读取", f"底层错误：{exc}")
    if head.startswith(b"%PDF"):
        return "pdf"
    # 扩展名说是 PDF、内容却不是 —— 常见于"改了后缀"或下载中断的半截文件。
    # 不显式报错的话会落到下面的默认分支当 Markdown 读，
    # 用户上传的是 PDF，收到的却是"Markdown 中未提取到正文文本"，完全对不上。
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        raise ExtractError(
            "这个文件不是有效的 PDF",
            "文件内容与 .pdf 扩展名不符：可能是改了后缀名，或者下载/导出不完整。"
            "请重新导出后再上传",
            "pdf",
        )
    if suffix == ".doc":
        raise ExtractError(
            "不支持旧版 .doc 格式",
            "请在 Word / WPS 里「另存为」.docx 后再上传",
            "docx",
        )
    # 旧版 .xls 是 OLE 复合文档（不是 zip），和 .xlsx 完全两种格式。
    # 直接说清怎么办，比落到"无法识别的压缩包格式"有用得多。
    if head.startswith(b"\xd0\xcf\x11\xe0") and suffix in (".xls", ".xlsx"):
        raise ExtractError(
            "不支持旧版 .xls 格式",
            "请在 Excel / WPS 里「另存为」.xlsx 后再上传",
            "xlsx",
        )
    if suffix == ".docx" and not head.startswith(b"PK"):
        raise ExtractError(
            "这个文件不是有效的 .docx",
            "文件内容与扩展名不符：可能是 .doc 改了后缀，或文件已损坏。"
            "请用 Word 重新另存为 .docx",
            "docx",
        )
    if head[:2] == b"PK":
        try:
            with zipfile.ZipFile(path) as zf:
                names = set(zf.namelist())
            if "word/document.xml" in names:
                return "docx"
            if any(n.startswith("ppt/") for n in names):
                raise ExtractError(
                    "这是 PowerPoint 文件，暂不支持",
                    "请把 .pptx 内容粘贴或另存为 .docx / .md 后再上传",
                    "pptx",
                )
            if any(n.startswith("xl/") for n in names):
                return "xlsx"
        except zipfile.BadZipFile:
            raise ExtractError(
                "文件扩展名是 Office 格式，但内容已损坏",
                "请重新另存一份再上传",
            )
        raise ExtractError(
            "无法识别的压缩包格式",
            "目前支持 PDF、Word(.docx)、Excel(.xlsx)、CSV(.csv)、Markdown(.md)", "zip")
    # CSV 没有魔数，只能看扩展名。**必须放在最后的 `return "md"` 之前**，
    # 否则会落到 Markdown 分支：整份表格被当成一段文本，列名和行列关系全丢。
    if suffix in (".csv", ".tsv", ".tab"):
        return "csv"
    return "md"


def get_extractor(path: Path, cfg: Config) -> BaseExtractor:
    if not path.exists():
        raise ExtractError("文件不存在", f"路径：{path}")
    size_mb = path.stat().st_size / 1024 / 1024
    if size_mb > cfg.max_upload_mb:
        raise ExtractError(
            f"文件过大（{size_mb:.1f} MB）",
            f"单文件上限 {cfg.max_upload_mb} MB，可拆分文档或修改 config.json 的 max_upload_mb",
        )
    if path.stat().st_size == 0:
        raise ExtractError("文件为空", "请确认上传的文件是否有内容")

    detected = sniff_format(path)
    declared = _EXT_MAP.get(path.suffix.lower())
    if declared and declared.file_type != detected:
        # 以文件真实内容为准，避免误判
        pass
    for ext in _EXTRACTORS:
        if ext.file_type == detected:
            return ext
    return MarkdownExtractor()


def extract_file(path: str | Path, cfg: Config | None = None) -> DocumentModel:
    cfg = cfg or Config.load()
    p = Path(path)
    extractor = get_extractor(p, cfg)
    return extractor.extract(p, cfg)
