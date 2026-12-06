"""分词与词性：统一封装 jieba，屏蔽词表加载与过滤细节。"""

from __future__ import annotations

import re
import threading
from pathlib import Path

import jieba
import jieba.posseg as pseg

from ..config import DATA_DIR

jieba.setLogLevel(60)

_CJK = re.compile(r"[\u4e00-\u9fa5]")
_ENG = re.compile(r"[A-Za-z]")
_NUM = re.compile(r"^[\d\.,%+\-:/]+$")
_TOKEN_CHARS = re.compile(r"[^\u4e00-\u9fa5A-Za-z0-9]")

_lock = threading.Lock()
_stop: set[str] | None = None
_ready = False


def _ensure_ready() -> None:
    global _ready
    if _ready:
        return
    with _lock:
        if _ready:
            return
        jieba.initialize()
        user_dict = DATA_DIR / "userdict.txt"
        if user_dict.exists():
            jieba.load_userdict(str(user_dict))
        _ready = True


_ensure_ready()


def stopwords() -> set[str]:
    global _stop
    if _stop is None:
        with _lock:
            if _stop is None:
                words: set[str] = set()
                path = DATA_DIR / "stopwords.txt"
                if path.exists():
                    for line in path.read_text(encoding="utf-8").splitlines():
                        w = line.strip()
                        if w and not w.startswith("#"):
                            words.add(w)
                _stop = words
    return _stop


def load_stopwords() -> set[str]:
    return stopwords()


def is_stopword(word: str) -> bool:
    return word.lower() in stopwords()


def add_user_words(words) -> None:
    for w in words:
        w = w.strip()
        if w:
            jieba.add_word(w)


def _valid(word: str, min_len: int) -> bool:
    if not word or _NUM.match(word):
        return False
    if not _CJK.search(word) and not _ENG.search(word):
        return False
    if len(word) < min_len:
        # 英文词允许 2 个字母，中文单字一律丢弃
        return bool(_ENG.search(word) and len(word) >= 2)
    return True


def tokenize(text: str, min_len: int = 2, remove_stop: bool = True) -> list[str]:
    """切词并过滤停用词、纯数字与标点。"""
    if not text:
        return []
    sw = stopwords() if remove_stop else set()
    out: list[str] = []
    for w in jieba.cut(text):
        w = w.strip()
        if not _valid(w, min_len):
            continue
        if remove_stop and w.lower() in sw:
            continue
        out.append(w)
    return out


def posseg_cut(text: str):
    """返回 [(词, 词性)]，jieba 词性标注用于实体抽取。"""
    return [(w, f) for w, f in pseg.cut(text)]


def dict_tag(word: str) -> str:
    """jieba **词典**里这个词的原始词性（不含 HMM 推断）。

    用途：HMM 会把常用词覆盖成 nr（`柳树`/`沙滩`/`索引` 在词典里其实也标 nr，
    这是 jieba 词表本身的噪声），但 `车间`/`管理层` 在词典里是 n ——
    用来挡住"姓氏字 + 常用词"合并出来的假人名。
    """
    return pseg.dt.word_tag_tab.get(word, "")


def normalize_token(word: str) -> str:
    return _TOKEN_CHARS.sub("", word)


def read_data_file(name: str) -> list[str]:
    path = DATA_DIR / name
    if not path.exists():
        return []
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
