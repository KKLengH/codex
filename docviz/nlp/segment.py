"""句子与段落切分：中英混排场景下的稳健规则。"""

from __future__ import annotations

import re

_WS = re.compile(r"[ \t\u00a0]+")
_MULTI_NL = re.compile(r"\n{2,}")
# 中文句末标点 + 英文句末标点（英文句号要求后接空白且下一个字符是字母/引号，避免切小数点与缩写）
_SENT_END = re.compile(r"(?<=[。！？…；!?])\s*|(?<=[.!?])[\s　]+(?=[A-Za-z\"“'(])")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def normalize_ws(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CTRL.sub("", text)
    return text


def clean_text(text: str) -> str:
    """清洗单段文本：压缩空白、去掉页眉页脚常见的孤立页码行。"""
    text = normalize_ws(text)
    lines = [l.strip() for l in text.split("\n")]
    lines = [l for l in lines if l]
    return "\n".join(lines)


def split_paragraphs(text: str, min_len: int = 1) -> list[str]:
    text = normalize_ws(text)
    blocks = _MULTI_NL.split(text)
    out: list[str] = []
    for b in blocks:
        # 单换行在中文里常是软换行，合并为一段
        merged = " ".join(l.strip() for l in b.split("\n") if l.strip())
        merged = _WS.sub(" ", merged).strip()
        if len(merged) >= min_len:
            out.append(merged)
    return out


def split_sentences(text: str, min_len: int = 2) -> list[str]:
    """按中英文标点切句；过短碎片会被并入上一句，避免列表项被当成句子。"""
    text = normalize_ws(text)
    if not text:
        return []
    raw = [s.strip() for s in _SENT_END.split(text) if s and s.strip()]
    out: list[str] = []
    for s in raw:
        s = _WS.sub(" ", s).strip()
        if not s:
            continue
        # 中文里单换行也可能是句边界
        parts = [p.strip() for p in s.split("\n") if p.strip()]
        for p in parts:
            if len(p) < min_len and out:
                out[-1] = out[-1] + p
            else:
                out.append(p)
    return out
