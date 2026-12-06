"""句长分布与可读性：直方图、章节走势、难词比例与代表长句。"""

from __future__ import annotations

from collections import Counter
from statistics import median

from ..config import Config
from ..models import DocumentModel
from ..nlp.segment import split_sentences
from ..nlp.tokenizer import tokenize

_BUCKETS = [(0, 10), (11, 20), (21, 30), (31, 40), (41, 50), (51, 70), (71, 1000)]


def _bucket_label(lo: int, hi: int) -> str:
    return f"{lo}-{hi}" if hi < 1000 else f"{lo} 字以上"


def readability(model: DocumentModel, cfg: Config) -> dict:
    body = model.text()
    sentences = split_sentences(body)
    lengths = [len(s) for s in sentences] or [0]

    hist = []
    counter = Counter()
    for n in lengths:
        for lo, hi in _BUCKETS:
            if lo <= n <= hi:
                counter[_bucket_label(lo, hi)] += 1
                break
    for lo, hi in _BUCKETS:
        label = _bucket_label(lo, hi)
        hist.append({"range": label, "count": counter.get(label, 0)})

    avg = sum(lengths) / len(lengths)
    med = median(lengths)

    # 难词：3 字及以上且出现次数不超过 2 次
    tokens = tokenize(body)
    freq = Counter(tokens)
    hard = sum(1 for t in tokens if len(t) >= 3 and freq[t] <= 2)
    hard_ratio = hard / max(1, len(tokens))

    # 中文可读性：句长 25 字左右最易读，长句与低频词各扣分
    penalty = abs(avg - 25) * 1.1 + hard_ratio * 45
    index = max(20, min(95, round(100 - penalty)))

    longest = sorted(zip(sentences, lengths), key=lambda x: x[1], reverse=True)[:3]
    by_chapter = []
    for title, text in model.chapter_texts():
        sents = split_sentences(text)
        if not sents:
            continue
        by_chapter.append(
            {
                "chapter": title[:30],
                "avg": round(sum(len(s) for s in sents) / len(sents), 1),
                "sentences": len(sents),
            }
        )

    return {
        "hist": hist,
        "avg": round(avg, 1),
        "median": int(med),
        "max": max(lengths),
        "index": index,
        "hard_ratio": round(hard_ratio, 4),
        "longest": [{"text": t[:160], "length": n} for t, n in longest],
        "by_chapter": by_chapter,
    }
