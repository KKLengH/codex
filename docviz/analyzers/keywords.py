"""关键词：TF-IDF + TextRank + 词频 融合打分，另产出词云与词性分布。"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from itertools import chain

from ..config import Config
from ..models import DocumentModel
from ..nlp.tokenizer import posseg_cut, tokenize
from ..nlp.schema_terms import is_empty_keyword

_POS_LABEL = {
    "n": "名词", "nr": "人名", "ns": "地名", "nt": "机构", "nz": "专有名词",
    "v": "动词", "vd": "动词", "vn": "动词", "a": "形容词", "ad": "形容词",
    "an": "形容词", "d": "副词", "m": "数量词", "q": "量词", "r": "代词",
    "p": "介词", "c": "连词", "u": "助词", "xc": "其他", "t": "时间",
    "f": "方位词", "s": "处所词", "eng": "英文",
}


def _docs_for_tfidf(model: DocumentModel) -> list[str]:
    """把文档切成多个"子文档"用于 TF-IDF：优先章节，章节不足则按段落滑窗。"""
    chapters = model.chapter_texts()
    if len(chapters) >= 3:
        docs = [t for _, t in chapters if len(t) > 30]
        if len(docs) >= 3:
            return docs
    paras = [p.text for p in model.body_paragraphs if len(p.text) > 10]
    if len(paras) < 6:
        return [model.text()] if model.text() else []
    group = max(1, len(paras) // 12)
    return ["\n".join(paras[i:i + group]) for i in range(0, len(paras), group)]


def _tfidf(doc_tokens: list[list[str]], vocab: set[str]) -> dict[str, float]:
    n = len(doc_tokens)
    if n == 0:
        return {}
    df: Counter[str] = Counter()
    tf_all: Counter[str] = Counter()
    for toks in doc_tokens:
        tf: Counter[str] = Counter(toks)
        for w in set(toks):
            if w in vocab:
                df[w] += 1
        tf_all.update(tf)
    total = sum(tf_all[w] for w in vocab) or 1
    out = {}
    for w in vocab:
        idf = math.log((n + 1) / (df.get(w, 0) + 0.5)) + 1
        out[w] = (tf_all[w] / total) * idf
    return out


def _textrank(doc_tokens: list[list[str]], window: int, iters: int = 20, d: float = 0.85) -> dict[str, float]:
    graph: dict[str, dict[str, float]] = defaultdict(dict)
    for toks in doc_tokens:
        length = len(toks)
        for i, w in enumerate(toks):
            for j in range(i + 1, min(i + 1 + window, length)):
                v = toks[j]
                if v == w:
                    continue
                graph[w][v] = graph[w].get(v, 0) + 1
                graph[v][w] = graph[v].get(w, 0) + 1
    if not graph:
        return {}
    score = {w: 1.0 for w in graph}
    for _ in range(iters):
        new = {}
        for w, neighbours in graph.items():
            total_w = sum(neighbours.values())
            if not total_w:
                new[w] = 1 - d
                continue
            s = 1 - d
            for v, weight in neighbours.items():
                denom = sum(graph[v].values())
                if denom:
                    s += d * weight / denom * score[v]
            new[w] = s
        score = new
    return score


def _minmax(scores: dict[str, float]) -> dict[str, float]:
    if not scores:
        return {}
    lo, hi = min(scores.values()), max(scores.values())
    if hi - lo < 1e-12:
        return {k: 1.0 for k in scores}
    return {k: (v - lo) / (hi - lo) for k, v in scores.items()}


def _pos_distribution(text: str, sample: int = 120_000) -> list[dict]:
    """词性分布（按采样文本统计，避免超长文档拖慢整体）。"""
    sample_text = text[:sample]
    counter: Counter[str] = Counter()
    for word, flag in posseg_cut(sample_text):
        if len(word) < 2:
            continue
        key = flag[:1] if flag[:1] in ("n", "v", "a") else flag
        counter[_POS_LABEL.get(key, _POS_LABEL.get(flag, "其他"))] += 1
    total = sum(counter.values()) or 1
    out = [{"name": k, "value": round(v / total * 100, 2)} for k, v in counter.most_common(8)]
    return out


def keywords_and_cloud(model: DocumentModel, cfg: Config) -> dict:
    docs = _docs_for_tfidf(model)
    doc_tokens = [tokenize(d) for d in docs]
    doc_tokens = [t for t in doc_tokens if t]
    if not doc_tokens:
        return {"top": [], "cloud": [], "pos": [], "total_tokens": 0, "vocab": 0}

    freq: Counter[str] = Counter(chain(*doc_tokens))
    vocab = {w for w, _ in freq.most_common(cfg.max_vocab)}
    tfidf = _tfidf(doc_tokens, vocab)
    tr = _textrank(doc_tokens, cfg.co_window)

    n_tfidf = _minmax(tfidf)
    n_tr = _minmax(tr)
    n_freq = _minmax({w: c for w, c in freq.items() if w in vocab})

    fused = {
        w: 0.45 * n_tfidf.get(w, 0.0) + 0.35 * n_tr.get(w, 0.0) + 0.20 * n_freq.get(w, 0.0)
        for w in vocab
    }
    ranked = [
        (w, s) for w, s in sorted(fused.items(), key=lambda kv: kv[1], reverse=True)
        if not is_empty_keyword(w)
    ]
    top_words = ranked[: cfg.top_keywords]
    top = [
        {"word": w, "score": round(s, 4), "count": freq[w]}
        for w, s in top_words
    ]
    cloud = [{"name": w, "value": freq[w]} for w, _ in freq.most_common(cfg.wordcloud_size * 3)
             if not is_empty_keyword(w)][: cfg.wordcloud_size]
    return {
        "top": top,
        "cloud": cloud,
        "pos": _pos_distribution(model.text()),
        "total_tokens": sum(freq.values()),
        "vocab": len(freq),
    }
