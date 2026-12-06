"""基础统计：规模、结构、词汇丰富度与阅读时长。"""

from __future__ import annotations

import re
from statistics import median

from ..models import DocumentModel
from ..nlp.segment import split_sentences
from ..nlp.tokenizer import tokenize

_CJK = re.compile(r"[\u4e00-\u9fa5]")
_ENG_WORD = re.compile(r"[A-Za-z][A-Za-z'\-]*")
_SPACE = re.compile(r"\s")
_DIGIT = re.compile(r"\d")


def basic_stats(model: DocumentModel) -> dict:
    body = model.text()
    sentences = split_sentences(body)
    sent_lens = [len(s) for s in sentences] or [0]

    cjk = len(_CJK.findall(body))
    eng_words = len(_ENG_WORD.findall(body))
    no_space = len(_SPACE.sub("", body))

    tokens = tokenize(body)
    vocab = len(set(tokens))
    ttr = round(vocab / len(tokens), 4) if tokens else 0.0

    # 中文按 400 字/分钟，英文按 200 词/分钟
    minutes = cjk / 400 + eng_words / 200

    paras = model.body_paragraphs
    para_lens = [len(p.text) for p in paras] or [0]

    return {
        "char_total": len(body),
        "char_no_space": no_space,
        "cjk_chars": cjk,
        "english_words": eng_words,
        "paragraphs": len(paras),
        "sentences": len(sentences),
        "chapters": max(1, len(model.chapters)),
        "avg_sentence_len": round(sum(sent_lens) / len(sent_lens), 1),
        "median_sentence_len": int(median(sent_lens)),
        "avg_paragraph_len": round(sum(para_lens) / len(para_lens), 1),
        "vocab_size": vocab,
        "ttr": ttr,
        "reading_minutes": round(minutes, 1),
        "digit_ratio": round(len(_DIGIT.findall(body)) / max(1, len(body)), 4),
        "english_ratio": round(eng_words * 5 / max(1, len(body)), 4),
    }
