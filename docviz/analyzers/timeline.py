"""时间线：从正文中抽取带时间标记的句子，按时间排序形成事件脉络。"""

from __future__ import annotations

import re
from collections import Counter

from ..config import Config
from ..models import DocumentModel
from ..nlp.segment import split_sentences
from .entities import _TIME_RES

_MAX_EVENTS = 24
_CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4}


def _parse(text: str) -> tuple[int, int, int] | None:
    t = re.sub(r"\s+", "", text)
    m = re.match(r"(\d{4})年(\d{1,2})月(\d{1,2})日", t)
    if m:
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.match(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", t)
    if m:
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.match(r"(\d{4})年(\d{1,2})月", t)
    if m:
        return (int(m.group(1)), int(m.group(2)), 0)
    m = re.match(r"(\d{4})年", t)
    if m:
        return (int(m.group(1)), 0, 0)
    m = re.match(r"(\d{1,2})月(\d{1,2})日", t)
    if m:
        return (0, int(m.group(1)), int(m.group(2)))
    m = re.match(r"([一二三四])季度", t)
    if m:
        return (0, _CN_NUM.get(m.group(1), 0) * 3, 0)
    if t in ("上半年", "一季度", "二季度"):
        return (0, 3, 0)
    if t in ("下半年", "三季度", "四季度"):
        return (0, 9, 0)
    m = re.match(r"(\d{4})", t)
    if m:
        return (int(m.group(1)), 0, 0)
    return None


def build_timeline(model: DocumentModel, cfg: Config) -> dict:
    hits: list[tuple[tuple[int, int, int], str, str, str]] = []
    counter: Counter[str] = Counter()

    for chapter_title, text in model.chapter_texts():
        for sent in split_sentences(text):
            found: list[str] = []
            for pattern in _TIME_RES:
                for m in pattern.finditer(sent):
                    found.append(re.sub(r"\s+", "", m.group(0)))
            if not found:
                continue
            for raw in found:
                key = _parse(raw)
                if key is None:
                    continue
                counter[raw] += 1
                hits.append((key, raw, sent.strip(), chapter_title))

    if not hits:
        return {"events": [], "note": "正文中未检测到明确的时间表达"}

    # 同一时间只保留最有信息量的一句
    best: dict[str, dict] = {}
    for key, raw, sent, chapter in hits:
        item = best.get(raw)
        if item is None or len(sent) > len(item["text"]):
            best[raw] = {
                "time": raw,
                "text": sent[:140],
                "chapter": chapter[:30],
                "_key": key,
            }

    events = sorted(best.values(), key=lambda x: x["_key"])
    for e in events:
        e.pop("_key", None)
    events = events[:_MAX_EVENTS]

    keys = [_parse(e["time"]) for e in events]
    keys = [k for k in keys if k]
    span = {}
    if keys:
        span = {"start": f"{keys[0][0] or '—'}", "end": f"{keys[-1][0] or '—'}"}
    return {"events": events, "span": span, "total": len(counter)}
