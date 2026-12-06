"""关键短语：n-gram + 互信息（凝固度）过滤，去掉跨停用词的噪声组合。"""

from __future__ import annotations

import math
from collections import Counter

from ..config import Config
from ..models import DocumentModel
from ..nlp.tokenizer import is_stopword, posseg_cut

_MIN_FREQ = 2


def _fragments(text: str) -> list[list[str]]:
    """按停用词把句子切成片段，只在片段内组合 n-gram。"""
    frags: list[list[str]] = []
    cur: list[str] = []
    for word, _flag in posseg_cut(text):
        if len(word.strip()) < 2 or is_stopword(word):
            if len(cur) >= 2:
                frags.append(cur)
            cur = []
            continue
        cur.append(word)
    if len(cur) >= 2:
        frags.append(cur)
    return frags


def key_phrases(model: DocumentModel, cfg: Config) -> dict:
    ngrams: Counter[str] = Counter()
    unigram: Counter[str] = Counter()
    total_uni = 0

    for para in model.body_paragraphs:
        for frag in _fragments(para.text):
            unigram.update(frag)
            total_uni += len(frag)
            for n in range(2, cfg.ngram_max + 1):
                for i in range(len(frag) - n + 1):
                    ngrams["".join(frag[i:i + n])] += 1

    if not ngrams:
        return {"top": [], "total": 0}

    scored: list[tuple[str, float, int]] = []
    for gram, count in ngrams.items():
        if count < _MIN_FREQ:
            continue
        # 用整体互信息近似凝固度：把短语当作整体 vs 各部分独立出现
        parts = [gram[:1], gram[-1:]] if len(gram) <= 2 else [gram[:2], gram[-2:]]
        p_gram = count / max(1, total_uni)
        p_parts = 1.0
        for p in parts:
            p_parts *= max(unigram.get(p, 1), 1) / max(1, total_uni)
        mi = math.log(max(p_gram, 1e-9) / max(p_parts, 1e-9))
        if mi <= 0:
            continue
        score = count * (1 + mi) * (1 + 0.1 * (len(gram) - 2))
        scored.append((gram, score, count))

    scored.sort(key=lambda x: x[1], reverse=True)

    # 去掉被更长高分词完全包含的短短语
    picked: list[dict] = []
    for gram, score, count in scored:
        if any(gram in p["phrase"] and gram != p["phrase"] for p in picked):
            continue
        picked.append({"phrase": gram, "score": round(score, 2), "count": count})
        if len(picked) >= cfg.top_phrases:
            break
    return {"top": picked, "total": len(ngrams)}
