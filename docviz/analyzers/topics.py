"""主题分布：关键词共现聚类（贪心），输出环形图与主题词卡。"""

from __future__ import annotations

from collections import Counter, defaultdict

from ..config import Config
from ..models import DocumentModel
from ..nlp.tokenizer import tokenize

_MAX_TOPICS = 6
_WORDS_PER_TOPIC = 6


def topic_distribution(model: DocumentModel, cfg: Config, keywords: dict | None = None) -> dict:
    kw = (keywords or {}).get("top") or []
    if len(kw) < 4:
        return {"topics": [], "note": "有效关键词不足，跳过主题聚类"}

    seed_words = [k["word"] for k in kw[:40]]
    seed_set = set(seed_words)
    weight = {k["word"]: k["count"] for k in kw}
    score = {k["word"]: k["score"] for k in kw}

    # 段落内共现
    cooc: dict[str, Counter] = defaultdict(Counter)
    for para in model.body_paragraphs:
        toks = [t for t in tokenize(para.text) if t in seed_set]
        for i, a in enumerate(toks):
            for b in toks[i + 1: i + 1 + cfg.co_window]:
                if a != b:
                    cooc[a][b] += 1
                    cooc[b][a] += 1

    assigned: set[str] = set()
    topics: list[dict] = []
    for seed in sorted(seed_words, key=lambda w: score.get(w, 0), reverse=True):
        if seed in assigned:
            continue
        members = [seed]
        neighbours = [
            (w, c) for w, c in cooc.get(seed, {}).items() if w not in assigned and w != seed
        ]
        neighbours.sort(key=lambda x: (x[1], score.get(x[0], 0)), reverse=True)
        for w, _c in neighbours[: _WORDS_PER_TOPIC - 1]:
            members.append(w)
        if len(members) < 2:
            continue
        assigned.update(members)
        total_weight = sum(weight.get(w, 1) for w in members)
        topics.append(
            {
                "name": " / ".join(members[:2]),
                "weight": total_weight,
                "words": [
                    {"word": w, "count": weight.get(w, 1), "score": round(score.get(w, 0), 3)}
                    for w in members
                ],
            }
        )
        if len(topics) >= _MAX_TOPICS:
            break

    total = sum(t["weight"] for t in topics) or 1
    for t in topics:
        t["percent"] = round(t["weight"] / total * 100, 2)
        t.pop("weight", None)

    unassigned = [w for w in seed_words if w not in assigned]
    return {
        "topics": topics,
        "coverage": round(len(assigned) / max(1, len(seed_words)), 3),
        "others": unassigned[:20],
    }
