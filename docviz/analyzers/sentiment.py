"""情感与语气：词典 + 否定翻转 + 程度副词加权，逐句打分后汇总到篇章与章节。"""

from __future__ import annotations

import math
import re
from collections import Counter

from ..config import Config
from ..models import DocumentModel
from ..nlp.segment import split_sentences
from ..nlp.tokenizer import _ensure_ready, posseg_cut, read_data_file

_NEGATIONS = {
    "不", "没", "没有", "无", "非", "未", "别", "莫", "勿", "不是", "不能", "无法",
    "难以", "并非", "未曾", "不曾", "未能", "缺少", "缺乏", "拒绝", "防止", "避免",
}
_DEGREES = {
    "极其": 2.4, "极为": 2.2, "极度": 2.4, "非常": 1.9, "十分": 1.8, "格外": 1.8,
    "特别": 1.8, "尤其": 1.7, "相当": 1.5, "很": 1.5, "太": 1.6, "最": 2.0,
    "大幅": 1.8, "显著": 1.8, "明显": 1.6, "进一步": 1.3, "更": 1.3, "较为": 0.8,
    "比较": 0.8, "稍": 0.6, "稍微": 0.6, "略": 0.7, "略微": 0.6, "有点": 0.7,
    "有些": 0.8, "过度": 1.9, "过于": 1.9, "严重": 1.9, "极大": 2.0, "极大程度": 2.2,
}
_EXCLAM = re.compile(r"[!！]")
_QUESTION = re.compile(r"[?？]")
_FIRST_PERSON = re.compile(r"我们|我方|本人|笔者|我认|我国")
_PASSIVE = re.compile(r"被|受到|遭受|得以")
_MODAL = re.compile(r"应该|必须|应当|需要|建议|亟需|务必")


def _lexicon() -> dict[str, float]:
    """情感词典：词<TAB>权重，范围为 -3 ~ 3。"""
    lex: dict[str, float] = {}
    for line in read_data_file("sentiment.txt"):
        parts = re.split(r"[,\t]", line, maxsplit=1)
        if len(parts) != 2:
            continue
        word = parts[0].strip()
        try:
            score = float(parts[1])
        except ValueError:
            continue
        if word:
            lex[word] = score
    return lex


_LEX: dict[str, float] | None = None


def sentiment_analysis(model: DocumentModel, cfg: Config) -> dict:
    global _LEX
    _ensure_ready()
    if _LEX is None:
        _LEX = _lexicon()

    body = model.text()
    sentences = split_sentences(body)
    if not sentences:
        return {"overall": {"score": 0.0, "label": "中性"}, "curve": [], "by_chapter": [], "tone": {}}

    scored: list[tuple[str, float]] = []
    pos_count = neg_count = neu_count = 0
    pos_samples: list[tuple[str, float]] = []
    neg_samples: list[tuple[str, float]] = []

    for sent in sentences:
        tokens = posseg_cut(sent)
        raw = 0.0
        hits = 0
        for i, (word, _flag) in enumerate(tokens):
            base = _LEX.get(word)
            if base is None:
                continue
            weight = base
            # 回溯窗口内的程度副词与否定词
            for j in range(max(0, i - 3), i):
                prev = tokens[j][0]
                if prev in _DEGREES:
                    weight *= _DEGREES[prev]
                elif prev in _NEGATIONS:
                    weight *= -0.8
            raw += weight
            hits += 1
        score = math.tanh(raw / 2.0) if hits else 0.0
        scored.append((sent, score))
        if score > 0.15:
            pos_count += 1
            pos_samples.append((sent, score))
        elif score < -0.15:
            neg_count += 1
            neg_samples.append((sent, score))
        else:
            neu_count += 1

    total = len(scored)
    avg = sum(s for _, s in scored) / total
    overall_score = round(math.tanh(avg * 2), 3)
    label = _label(overall_score)

    # 句子滚动窗口曲线：每 20 句一段，观察情绪走向
    window = max(1, total // 30) if total > 60 else max(1, total // 10)
    curve = []
    for i in range(0, total, window):
        chunk = scored[i:i + window]
        curve.append(
            {
                "index": i + len(chunk),
                "score": round(sum(s for _, s in chunk) / len(chunk), 3),
            }
        )

    by_chapter = []
    for title, text in model.chapter_texts():
        if not text.strip():
            continue
        sents = split_sentences(text)
        if not sents:
            continue
        vals = []
        for sent in sents:
            raw = sum(
                _LEX.get(w, 0.0)
                for w, _f in posseg_cut(sent)
            )
            vals.append(math.tanh(raw / 2.0))
        by_chapter.append(
            {
                "chapter": title[:30],
                "score": round(sum(vals) / len(vals), 3),
                "label": _label(sum(vals) / len(vals)),
                "sentences": len(sents),
            }
        )

    exclam = len(_EXCLAM.findall(body))
    question = len(_QUESTION.findall(body))
    first_person = len(_FIRST_PERSON.findall(body))
    passive = len(_PASSIVE.findall(body))
    modal = len(_MODAL.findall(body))
    digits = len(re.findall(r"\d", body))
    chars = max(1, len(body))

    tone_labels = []
    if digits / chars > 0.02:
        tone_labels.append("数据驱动")
    if question / max(1, total) > 0.05:
        tone_labels.append("设问引导")
    if exclam / max(1, total) > 0.03:
        tone_labels.append("情绪外显")
    if first_person / max(1, total) > 0.05:
        tone_labels.append("第一人称叙述")
    if passive / chars * 1000 > 0.6:
        tone_labels.append("被动表述")
    if modal / max(1, total) > 0.05:
        tone_labels.append("主张与倡议")
    if not tone_labels:
        tone_labels.append("客观陈述")

    def _samples(pairs: list[tuple[str, float]], n: int = 3) -> list[dict]:
        pairs = sorted(pairs, key=lambda x: abs(x[1]), reverse=True)[:n]
        return [{"text": t[:120], "score": round(s, 3)} for t, s in pairs]

    return {
        "overall": {
            "score": overall_score,
            "label": label,
            "positive": pos_count,
            "negative": neg_count,
            "neutral": neu_count,
            "pos_ratio": round(pos_count / total, 3),
            "neg_ratio": round(neg_count / total, 3),
            "neu_ratio": round(neu_count / total, 3),
        },
        "curve": curve,
        "by_chapter": by_chapter,
        "samples": {"positive": _samples(pos_samples), "negative": _samples(neg_samples)},
        "tone": {
            "labels": tone_labels,
            "exclam": exclam,
            "question": question,
            "first_person": first_person,
            "passive": passive,
            "modal": modal,
            "digit_density": round(digits / chars * 100, 2),
        },
    }


def _label(score: float) -> str:
    if score > 0.35:
        return "积极"
    if score > 0.1:
        return "偏积极"
    if score < -0.35:
        return "消极"
    if score < -0.1:
        return "偏消极"
    return "中性"
