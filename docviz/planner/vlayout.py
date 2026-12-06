"""竖排表格还原：表格被解析成「每行一个单元格」时的兜底通道。

很多来源会把表格拆成一行一个单元格的段落序列：

    2026年9月工业生产者价格主要数据
    环比涨跌幅
    （%）
    同比涨跌幅
    （%）
    一、工业生产者出厂价格
    1.2
    5.0
    2.3
    生产资料
    1.4
    6.5
    3.3
    ...

网页正文转 Markdown、无框线 PDF、Word 复制粘贴都会这样。这些段落
单独看都不是句子：落进「叙述句三元组」通道只能产出
`主体=（未指明）／指标=涨跌幅／数值=1.2` 这类没有来源的碎片；
接上模型抽取后更糟 —— 模型会逐格提问，一份 PPI 公报从 73 行涨到 299 行。

识别依据只有两条，都不依赖领域词表：

1. **连续碎片**：一串段落，每段都短（≤ 24 字）且不含句末标点；
2. **数值成组重复**：连续数值段的长度取众数，众数 ≥ 2 且稳定出现 ≥ 3 次
   —— 这就是列数。标签段 + n 个数值段构成一行。

表头用「括号闭合」切分：`环比涨跌幅` + `（%）` 是一列，
`1—9月` 没有括号所以是下一列的前缀，拼成 `1—9月同比涨跌幅（%）`。
拼出来的列数必须**正好等于**推断出的列数，否则整张表放弃还原 ——
宁可不出这张表，也不要造一张列名错位的表（错位的列名会让结论层
算出"列2分布"这种看着像结论、实则无意义的东西）。
"""

from __future__ import annotations

import re
from collections import Counter

from ..models import DocumentModel, TableBlock

# 整格就是一个数值（可带正负号、千分位、百分号）
_NUM_CELL = re.compile(r"^[+-]?\d{1,9}(?:[.,]\d{1,4})?\s*[%％]?$")
# 句末标点：出现了就说明这是句子，不是表格格
_SENT_END = re.compile(r"[。！？；!?;]")
_CJK = re.compile(r"[\u4e00-\u9fff]")

_MAX_CELL_LEN = 24          # 单元格长度上限（表格格一般很短）
_MIN_RUN = 8                # 一个竖排表格至少这么多碎片段落
_MIN_ROWS = 2               # 至少 2 行数据
_MIN_NUM_SHARE = 0.35       # 数值段占比下限


def cell_kind(text: str) -> str:
    """把一个段落归类为 num / label / text。"""
    t = (text or "").strip()
    if not t:
        return "empty"
    if _NUM_CELL.match(t):
        return "num"
    if len(t) <= _MAX_CELL_LEN and not _SENT_END.search(t):
        return "label"
    return "text"


def is_bare_number(sent: str) -> bool:
    """整句只有一个数值（可带单位符号），没有任何实词。

    这是「叙述句通道」的闸门：`1.2` / `-0.1%` / `7.7` 这种段落
    在任何文档里都不构成事实陈述，抽出来的每条都是无主体的碎片。
    判据只看"去掉数值和标点后还剩不剩汉字"，不需要领域词表。
    """
    s = re.sub(r"[\s，,、；;：:（）()\[\]【】\-—–~～]", "", sent or "")
    s = re.sub(r"^[+-]?\d+(?:[.,]\d+)?", "", s)
    s = re.sub(r"^[%％]+", "", s)
    return not _CJK.search(s)


def _runs(paragraphs) -> list[tuple[int, int]]:
    """把段落切成连续的「碎片段」区间 [start, end)。"""
    out: list[tuple[int, int]] = []
    start = -1
    for i, p in enumerate(paragraphs):
        k = cell_kind(p.text) if p.kind not in ("heading", "table") else "text"
        if k in ("num", "label"):
            if start < 0:
                start = i
        else:
            if start >= 0 and i - start >= _MIN_RUN:
                out.append((start, i))
            start = -1
    if start >= 0 and len(paragraphs) - start >= _MIN_RUN:
        out.append((start, len(paragraphs)))
    return out


def _num_run_lengths(kinds: list[str]) -> list[int]:
    """连续数值段的长度序列。`1.2 5.0 2.3` → 3。"""
    lens, cur = [], 0
    for k in kinds:
        if k == "num":
            cur += 1
        elif cur:
            lens.append(cur)
            cur = 0
    if cur:
        lens.append(cur)
    return lens


def _infer_ncols(kinds: list[str]) -> int:
    """列数 = 连续数值段长度的众数，且必须有足够的一致性。"""
    lens = _num_run_lengths(kinds)
    if not lens:
        return 0
    cnt = Counter(lens)
    ncols, hits = cnt.most_common(1)[0]
    if ncols < 2 or hits < 3:
        return 0
    # 一致性：众数要占全部数值段的多数，否则是排版噪声而非表格
    if hits / len(lens) < 0.6:
        return 0
    return ncols


# 表标题前缀：`表1　`、`图2　`、网页复制带出来的 `点击下载：相关数据表`
_NAME_PREFIX = re.compile(r"^点击下载\s*[:：]")
_TABLE_NO = re.compile(r"^[^\s]*?表\s*\d+[\u3000\s]+")
_SPACES = re.compile(r"[\u3000\s]+")


def _clean_name(s: str) -> str:
    """清洗列名/标题：去掉表号前缀，全角空格归一。

    网页版统计公报的表格复制成文本后，列名常和表标题粘在一起：
    `表1　2026年前三季度全国居民收支主要数据指标绝对量（元）`。
    数值本身是对的，但这种列名进了图表标签会挤成一团，
    而且 `_profile` 可能因为太长判不出类型。
    """
    t = _NAME_PREFIX.sub("", (s or "").strip())
    t = _TABLE_NO.sub("", t)
    t = _SPACES.sub(" ", t).strip()
    # 汉字之间的空格是原表对齐用的（`地　区`），不是词的一部分；英文列名要保留
    t = re.sub(r"(?<=[\u4e00-\u9fff]) (?=[\u4e00-\u9fff])", "", t)
    return t[:30]


def _split_header(parts: list[str], ncols: int) -> tuple[str, list[str]] | None:
    """把表头段落拼成 ncols 个列名。拼不出正好 ncols 个就返回 None。

    `环比涨跌幅` + `（%）` → `环比涨跌幅（%）`
    `1—9月`（无括号）→ 作为前缀并入下一列
    """
    if not parts:
        return None
    caption = ""
    # 首段若较长且不含单位括号，是表格标题而不是列名
    if len(parts) > ncols and len(parts[0]) > 12 and not re.search(r"[（(]", parts[0]):
        caption, parts = parts[0], parts[1:]

    raw: list[str] = []
    cur = ""
    for p in parts:
        if p.startswith(("（", "(")):
            raw.append(cur + p)
            cur = ""
        elif cur:
            raw.append(cur)
            cur = p
        else:
            cur = p
    if cur:
        raw.append(cur)

    # 没有括号收尾的列名当下一列的前缀（`1—9月` + `同比涨跌幅（%）`）
    cols: list[str] = []
    prefix = ""
    for c in raw:
        if re.search(r"[（(][^）)]*[）)]$", c):
            cols.append(prefix + c)
            prefix = ""
        else:
            prefix += c
    if prefix:
        cols.append(prefix)

    cols = [_clean_name(c) for c in cols]
    if any(not c for c in cols):
        return None
    if len(cols) != ncols:
        return None
    if len(set(cols)) != len(cols):       # 列名重复 → 无法区分，放弃
        return None
    return caption, cols


def _build_rows(kinds: list[str], texts: list[str], ncols: int) -> list[tuple[str, list[str]]]:
    """按结构配对「标签 + ncols 个数值」，而不是按两个列表的索引配对。

    这个区别是要紧的。统计公报的表格里常见「分节标题 + 行标签」连续两个标签：

        三、主要行业出厂价格      ← 分节标题，后面没有数值
        煤炭开采和洗选业          ← 真正的行标签
        9.5
        35.3
        10.6

    早期版本把 labels 和 nums 各自抽成列表、按下标配对，遇到这种结构就整体
    错位一格：`三、主要行业出厂价格` 抢走了 `煤炭开采和洗选业` 的三个数，
    榜首因此变成 35.3%（PPI 总水平才 5.0%），而且后面每一行都跟着错。
    错位的表格比没有表格更糟 —— 图照样画得出来，只是每个数都挂错了名字。

    现在按序列扫描：遇到标签开新行，数值填满 ncols 就提交；没等到数值
    就来了下一个标签，说明前一个是分节标题，直接丢掉。
    """
    rows: list[tuple[str, list[str]]] = []
    label: str | None = None
    nums: list[str] = []
    for t, k in zip(texts, kinds):
        if k == "label":
            label, nums = t, []          # 前一个标签若没凑满数值，视为分节标题
        elif k == "num" and label is not None:
            nums.append(t)
            if len(nums) == ncols:
                rows.append((label, nums))
                label, nums = None, []
    return rows


def recover_vertical_tables(model: DocumentModel) -> list[TableBlock]:
    """从竖排碎片段落还原表格。认不出来就返回空列表。"""
    out: list[TableBlock] = []
    paras = model.paragraphs
    for start, end in _runs(paras):
        seg = paras[start:end]
        texts = [p.text.strip() for p in seg]
        kinds = [cell_kind(t) for t in texts]
        n_num = kinds.count("num")
        if n_num < 2 or n_num / len(kinds) < _MIN_NUM_SHARE:
            continue
        ncols = _infer_ncols(kinds)
        if not ncols:
            continue

        # 第一个数值段之前的部分是表头（含首行标签前的列名区）
        first_num = kinds.index("num")
        header_end = max(0, first_num - 1)          # first_num-1 是首行标签
        header = _split_header(texts[:header_end], ncols)
        if header is None:
            continue
        caption, cols = header

        # 首行标签之后：标签与数值按结构配对（分节标题会被自动丢掉）
        tail_kinds = kinds[header_end:]
        tail_texts = texts[header_end:]
        n_label = tail_kinds.count("label")
        n_num = tail_kinds.count("num")
        if n_label < _MIN_ROWS or n_num < ncols * _MIN_ROWS:
            continue

        body = _build_rows(tail_kinds, tail_texts, ncols)
        if len(body) < _MIN_ROWS:
            continue
        # 凑不成整行的标签占比过高 → 列数推断多半是错的，整表放弃
        if n_num % ncols and len(body) < n_label * 0.6:
            continue

        rows = [[lab] + cells for lab, cells in body]
        out.append(TableBlock(rows=[["项目"] + cols] + rows,
                              chapter=seg[0].chapter,
                              caption=_clean_name(caption)))
    return out
