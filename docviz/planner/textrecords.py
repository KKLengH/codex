"""通道 D：文本原生记录集 —— 没有表格，也要能重建出结构化数据。

当文档是散装叙述文字时，前三条通道（显式表格 / 竖线对齐文本 / 清单条目）
基本拿不到东西，只剩下极少数"数字 + 量词"的三元组，记录数太少，
自然推不出几张图 —— 这是"图少"的根因，不是图表模板不够。

这一层换一个思路，也是文本挖掘（text-as-data）的主流做法：

    不把"表格"当作唯一的数据来源，而是把**语言单元本身**当记录。
    每个句子 = 一条记录，每一个 NLP 标注 = 一个维度列。

    篇章切分 → 逐句打标（章节 / 论述功能 / 情感 / 主题 / 实体 / 时间 / 位置）
            → 拼成一张宽表 → 之后所有分析视角与普通表格完全一致。

三张表：
  D1 句子画像    行 = 句子        列 = 所在章节/论述功能/情感/情感分/主导主题/数据句/句长/进度
  D2 实体提及    行 = 一次提及    列 = 实体/实体类型/情感/所在章节/进度
  D3 事件时间线  行 = 一个事件    列 = 时期/主体/事件类别/所在章节

出图能力：主题构成、论述功能构成、章节×功能交叉、实体排名、
情感分组对比、句长分布、事件时间趋势 —— 全部不依赖原文有没有表格。
"""

from __future__ import annotations

import math
import re
from collections import Counter

from ..models import DocumentModel
from ..nlp.segment import split_sentences
from ..nlp.tokenizer import _ensure_ready, posseg_cut, tokenize
from ..nlp.units import UNIT_PATTERN
from .records import (RecordSet, _build_vocab, _pick_subject, _profile,
                      _subject_type)

_MAX_SENTS = 4000
_MIN_SENT_CHARS = 6
_PROGRESS_BUCKETS = 10

# ---------------------------------------------------------------- 论述功能
# 顺序即优先级：先判"问题/结论"这类强意图句，最后才是背景与数据
_FUNC_RULES: list[tuple[str, re.Pattern]] = [
    ("提出问题", re.compile(r"[?？]|为何|为什么|如何|怎样|是否|能否|什么因素")),
    ("结论判断", re.compile(r"因此|所以|综上|总之|总体(?:看|上)?|可见|表明|说明|"
                            r"由此|意味着|归结为|一言以蔽|总的来说|换句话说")),
    ("对策建议", re.compile(r"应(?:当|该)?|必须|需要|建议|亟需|务必|要进一步|"
                            r"鼓励|推动|加强|完善|加快|优化|提升对策|采取措施|着力")),
    ("举例说明", re.compile(r"例如|比如|譬如|以[^，。]{0,8}为例|具体来看|典型的是|如[:：]")),
    ("转折对比", re.compile(r"但是|然而|尽管|不过|反之|与此同时|相反|却|虽然")),
    ("陈述事实", re.compile(r"\d")),
]
_FUNC_FALLBACK = "背景铺垫"

# ---------------------------------------------------------------- 事件类别
# 刻意用"语义通用"的动词类，不绑定某个业务领域：
# 换成"政策/成果/会议/项目"那种领域词表，历史类文档会整列落进"其他事项"。
_EVENT_RULES: list[tuple[str, re.Pattern]] = [
    ("建置与沿革", re.compile(r"设置|设立|置|建|建立|成立|改称|复名|废|迁|并入|"
                              r"归属|归入|划归|统辖|管辖|定都|初都")),
    ("营造与工程", re.compile(r"开凿|修建|修筑|建成|营造|扩建|竣工|采集|数字化|"
                              r"推进|实施|开工|完成|启动")),
    ("冲突与变动", re.compile(r"战争|战乱|打败|击败|击破|进攻|防御|消灭|占据|占领|"
                              r"控制|归服|崛起|吞并|赶走|盗运|流失|损失|破坏")),
    ("认定与收录", re.compile(r"列为|列入|评为|获评|入选|认定|收录|登录|发现|出土|"
                              r"公布|授予|命名|称为|被誉为")),
    ("规模与指标", re.compile(r"增长|下降|上升|回落|达到|超过|不足|占比|累计|"
                              r"接待|现存|出土|总人口|总面积|年产")),
]
_EVENT_FALLBACK = "其他事项"

# 任意纪年：公元前111年 / 前111年 / 366年 / 1900年 —— 历史类文档若只认 19xx/20xx 会全漏
_TIME_PAT = re.compile(r"(公元前|前)?\s*((?:19|20)\d{2}|\d{1,4})\s*年(?:\s*(\d{1,2})\s*月)?")
_TIME_PAT_LOOSE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")

# ---------------------------------------------------------------- 情感

_LEX: dict[str, float] | None = None
_NEG = None
_DEG = None


def _ensure_sent() -> None:
    """复用情感模块的词典与规则，保证与"情感与语气"区块口径一致。"""
    global _LEX, _NEG, _DEG
    if _LEX is not None:
        return
    try:
        from ..analyzers.sentiment import _DEGREES, _NEGATIONS, _lexicon
        _LEX, _NEG, _DEG = _lexicon(), _NEGATIONS, _DEGREES
    except Exception:                      # 情感模块不可用时，情感相关列留空即可
        _LEX, _NEG, _DEG = {}, set(), {}


def sentence_score(sent: str) -> float:
    """单句情感分（-1 ~ 1），与全篇情感曲线同一套词典与权重。"""
    _ensure_sent()
    if not _LEX:
        return 0.0
    toks = posseg_cut(sent)
    raw = 0.0
    hits = 0
    for i, (word, _flag) in enumerate(toks):
        base = _LEX.get(word)
        if base is None:
            continue
        w = base
        for j in range(max(0, i - 3), i):
            prev = toks[j][0]
            if prev in _DEG:
                w *= _DEG[prev]
            elif prev in _NEG:
                w *= -0.8
        raw += w
        hits += 1
    return math.tanh(raw / 2.0) if hits else 0.0


def _sent_label(score: float) -> str:
    return "正面" if score > 0.15 else ("负面" if score < -0.15 else "中性")


# ---------------------------------------------------------------- 主题

def _topic_scorers(topics: list[dict]) -> list[tuple[str, dict[str, float]]]:
    """把主题簇变成"词 → 权重"的打分器，用于给每个段落标主导主题。"""
    out: list[tuple[str, dict[str, float]]] = []
    for t in topics or []:
        words = {w["word"]: float(w.get("score") or 1.0)
                 for w in (t.get("words") or []) if w.get("word")}
        if len(words) >= 2:                # 只有 1 个词的"主题"不可靠
            out.append(((t.get("name") or "").split(" / ")[0][:12], words))
    return out[:8]


def _dominant_topic(para: str, scorers: list[tuple[str, dict[str, float]]]) -> str:
    if not scorers:
        return ""
    toks = tokenize(para)
    if not toks:
        return ""
    cnt = Counter(toks)
    best, best_score = "", 0.0
    for name, words in scorers:
        s = sum(words.get(w, 0.0) * min(3, c) for w, c in cnt.items() if w in words)
        if s > best_score:
            best, best_score = name, s
    return best if best_score > 0 else ""


# ---------------------------------------------------------------- 语义标度（D4）
# "原文没有数字"不等于"不可量化"。定量与定性之间还有一整片地带，
# 关键是分清它是**可复算的**还是**被想象的**：
#   T2 可计数    —— 数出来的（提及次数、事件次数、句子数），任何人重数结果一致
#   T3 序数编码  —— "显著提升 / 略有改善" 编成 3 / 2 / 1，只保序不保距
#   T4 模糊量词  —— "大部分 / 少数" 映射成区间，只能给范围不能给点
# 三者的共同点：映射规则公开、可从原文复核。
# 与之相对的是 T5 无依据数值 —— 那才是必须拒绝的幻觉。
_DEGREE_SCALE: list[tuple[int, re.Pattern]] = [
    (3, re.compile(r"显著|大幅|明显|极大|迅猛|飞速|剧(?:烈|增)|全面|高度|充分|"
                   r"极大程度|大幅度|远超|大幅")),
    (2, re.compile(r"较为|有所|一定|逐步|持续|进一步|稳步|不断|较快|较大|"
                   r"明显|普遍|广泛")),
    (1, re.compile(r"略有|略微|轻微|稍微|稍|基本|初步|小幅")),
]
_UP = re.compile(r"增长|上升|提高|提升|改善|增强|扩大|加快|增加|上涨|回升|优化|"
                 r"进步|突破|领先|高于|超过|繁荣|发展|壮大|完善|恢复|畅通|"
                 r"成为支柱|兴起|兴盛|提高|攀升|走高|激增|猛增|加大")
_DOWN = re.compile(r"下降|减少|降低|下滑|回落|恶化|削弱|萎缩|放缓|不足|缺乏|"
                   r"落后|低于|流失|损失|压力|制约|受限|困难|挑战|破坏|"
                   r"盗运|战乱|极端|干旱|稀少|依赖|盗掘|侵占|威胁|"
                   r"加剧|走低|减弱|收窄")
_FLAT = re.compile(r"持平|稳定|不变|保持|维持|相当|接近")
# "没有得到改善""未能提升"：否定词会让方向翻转
_NEGATION_FLIP = re.compile(
    r"(?:没有|未能|并未|无法|难以|未|不)(?=[^，。；]{0,6}?(?:增长|提升|改善|增加|"
    r"提高|达到|完成|解决|缓解))"
)


_UNIT_WORDS = set(UNIT_PATTERN.split("|"))
# 注意：必须是字符串列表，写成 set("建立产生…") 会被拆成单字，黑名单等于没有
_NOT_ASPECT = {
    "建立", "产生", "进行", "开展", "实现", "达到", "成为", "具有", "存在", "出现",
    "位于", "属于", "包括", "由于", "因此", "所以", "但是", "然而", "通过", "随着",
    "主要", "目前", "近年", "近年来", "其中", "其中", "同时", "此外", "另外",
}

# 不应作为"被评价方面"的词：时间/比较词、方向/程度词。
# 旧逻辑取"权重最高"的关键词当方面，导致"同比/上年/下降"这类高频时间/方向词
# 挤掉真正被评价的主题（资产负债率/空气质量/活跃度）。这些词一旦出现就应排除。
_ASPECT_BLOCK = {
    # 时间 / 比较
    "同比", "环比", "上年", "同年", "年末", "年初", "当月", "本月", "本期", "同期",
    "各期", "累计", "季度", "月度", "全年", "近年", "近年来", "目前", "当前", "现在",
    "当下", "当期", "上期", "下期", "逐月", "逐季", "上半年", "下半年", "以来",
    "期内", "期末",
    # 方向 / 程度（与 _UP/_DOWN/_FLAT 同源，避免把"上升/下降"本身当方面）
    "增长", "上升", "提高", "提升", "改善", "增强", "扩大", "加快", "增加", "上涨",
    "回升", "优化", "进步", "突破", "领先", "超过", "繁荣", "发展", "壮大", "完善",
    "恢复", "畅通", "下降", "减少", "降低", "下滑", "回落", "恶化", "削弱", "萎缩",
    "放缓", "不足", "缺乏", "落后", "低于", "流失", "损失", "压力", "制约", "受限",
    "困难", "挑战", "破坏", "持平", "稳定", "不变", "保持", "维持", "相当", "接近",
    "显著", "大幅", "明显", "较大", "有所", "逐步", "持续", "进一步", "稳步", "不断",
    "较快", "普遍", "广泛", "较为", "一定", "略有", "略微", "轻微", "稍微", "基本",
    "初步", "小幅",
}


def _is_aspect(w: str) -> bool:
    """能不能当"被评价的方面"：数字、单位、纯动词都不行。"""
    if len(w) < 2 or w in _UNIT_WORDS or w in _NOT_ASPECT:
        return False
    return not re.fullmatch(r"[\d.,%％]+", w)


def _stage(sent: str) -> tuple[str, int, str, int]:
    """从一句定性描述里解出 (方向, 等级, 命中的程度词, 方向词位置)。"""
    degree = 1
    word = ""
    for lvl, pat in _DEGREE_SCALE:
        m = pat.search(sent)
        if m:
            degree, word = lvl, m.group(0)
            break
    if _FLAT.search(sent) and not (_UP.search(sent) or _DOWN.search(sent)):
        return "持平", 0, word, 0
    mu, md = _UP.search(sent), _DOWN.search(sent)
    if mu and not md:
        direction, pos = 1, mu.start()
    elif md and not mu:
        direction, pos = -1, md.start()
    elif mu and md:                        # "增长但压力增大"这类并列，以后出现者为准
        if mu.start() > md.start():
            direction, pos = 1, mu.start()
        else:
            direction, pos = -1, md.start()
    else:
        return "", 0, word, 0
    if _NEGATION_FLIP.search(sent):
        direction *= -1
    return ("上升" if direction > 0 else "下降"), direction * degree, word, pos


# 主语左侧的功能词前缀（不碰会成词的字：全/增/减/总/国/中/经/日…）
_ASPECT_LEAD = set("是在由对从为的把被将向着与和及或而其此该本各每的了之与也都才又再很更最不无有")
# 主语尾部的时间/比较/程度修饰（"城市功能品质持续" → "城市功能品质"）
_ASPECT_TRAIL_TIME = re.compile(
    r"(?:同比|环比|上年|同年|年末|年初|当月|本月|本期|同期|累计|全年|近年|目前|当前|"
    r"现在|以来|期内|期末|持续|有所|明显|逐步|不断|稳步|进一步|仍然|依然|显著|大幅|"
    r"略微|基本|均|都|也|仍|正|在|将|已|一直|继续|略有)+$"
)
_ASPECT_TRAIL = re.compile(r"(?:的|了|是|在|为|达|至|到)+$")


def _noun_aspect(prefix: str) -> str:
    """从方向词之前的文本里取被评价的主语（名词短语）。

    中文语序：主语 → 数量/状语 → 方向词，主语在**子句开头、数量之前**
    （"云服务板块收入 13.1 亿元，同比增长" → 方面是"云服务板块收入"）。
    不依赖 jieba 词性：实测它把"收入"标成动词(v)、"服务"标成 vn，
    会切断名词短语、只取到"板块"。改用纯位置启发式：
    去尾部时间/副词 → 取最后逗号子句 → 截首个数字 → 去首功能词。
    """
    s = prefix
    for ch in "。；：\n":
        p = s.rfind(ch)
        if p >= 0:
            s = s[p + 1:]
            break
    for _ in range(3):                       # 尾部时间/副词可能叠加，反复剥
        t = _ASPECT_TRAIL_TIME.sub("", s).strip(" ，、,;；:：\t")
        if t == s:
            break
        s = t
    for ch in "，,":                          # 取最后一个逗号之后的子句（主语所在）
        p = s.rfind(ch)
        if p >= 0:
            s = s[p + 1:]
            break
    # 剥掉开头的年份/日期（"2025 年行业竞争加剧" → "行业竞争"），
    # 否则下面的"截首个数字"会把主语连同年份一起砍空
    s = re.sub(r"^\s*(?:\d{4}\s*年(?:\s*\d{1,2}\s*月)?|\d{1,2}\s*月(?:\s*\d{1,2}\s*日)?"
               r"|\d{4}[-/]\d{1,2}(?:[-/]\d{1,2})?)\s*", "", s)
    m = re.search(r"\d", s)                  # 主语在首个数量之前
    if m:
        s = s[:m.start()]
    s = s.strip(" ，、,;；:：\t")
    while len(s) > 2 and s[0] in _ASPECT_LEAD:
        s = s[1:]
    s = _ASPECT_TRAIL.sub("", s).strip()
    if len(s) < 2 or s in _ASPECT_BLOCK or not _is_aspect(s):
        return ""
    return s[:12]


def _aspect(sent: str, kw: dict[str, float], topic: str, pos: int) -> str:
    """这句在评价"什么"：方向词之前的主语名词短语（优先），
    不行退回段落主题，最后才用"整体"。"""
    if pos:
        cand = _noun_aspect(sent[:pos])
        if cand:
            return cand
    # 退回主题时同样要过滤：主题名可能就是"毫米 / 蒸发"这种量纲词
    for part in (topic or "").split(" / "):
        if _is_aspect(part) and part not in _ASPECT_BLOCK:
            return part[:12]
    return "整体"


def stance_scale_set(model: DocumentModel, ctx: dict) -> RecordSet | None:
    """把定性描述转成序数刻度，让"没有数字的文档"也能有可比的量化维度。"""
    units = _iter_units(model)
    if not units:
        return None
    kw = _kw_weight(ctx)
    scorers = _topic_scorers((ctx or {}).get("topics") or [])
    rows: list[dict] = []
    cache: dict[str, str] = {}
    for ch, para, sent in units:
        # 按子句切分来**检测**方向词：一句里常含多个被评价方面
        # （"行业竞争加剧，价格压力上升"），整句只取一个方向词会丢掉前一个方面。
        # 但取方面时用**整句前缀**（sent[:全局位置]）：切出来的"同比增长 42.6%"
        # 这类子句自身没有主语，必须回到整句才取得到"云服务板块收入"。
        offset = 0
        for clause in re.split(r"[，,；;]", sent):
            direction, level, word, pos = _stage(clause)
            if direction:
                if para not in cache:
                    cache[para] = _dominant_topic(para, scorers)
                rows.append({
                    "方面": _aspect(sent, kw, cache[para], offset + pos),
                    "方向": direction,
                    "等级": level,
                    "强度": abs(level),
                    "程度词": word or "（未修饰）",
                    "所在章节": ch,
                })
            offset += len(clause) + 1          # 分隔符均为单字符
    if len(rows) < 6:
        return None
    rs = RecordSet(
        name="语义标度（定性描述 → 序数刻度）",
        source="text-stance",
        columns=["方面", "方向", "等级", "强度", "程度词", "所在章节"],
        rows=rows,
        note=f"从 {len(rows)} 句定性描述中解出方向与强度",
        caveat="「等级」是序数编码（方向 × 程度：显著=3 / 有所=2 / 略有=1），"
               "不是原文数值；只能比较方向与强弱次序，不能当绝对量作差或求和",
        tier="T3",
        # 程度词与方向是"等级"的编码依据，拿它们分组只是在复述编码规则，不是发现
        group_exclude=["程度词", "方向", "强度"],
        # 只有「等级」是元维度：它是我们按程度词编出来的序数刻度。
        # 「方面」不是——"文档在哪些方面表态"讲的就是文档内容本身
        # （投资/消费/出口…），把它当元标签会让这类结论整体让位给三元组。
        meta_cols=["等级"],
    )
    _profile(rs)
    return rs


# ---------------------------------------------------------------- 遍历

def _iter_units(model: DocumentModel) -> list[tuple[str, str, str]]:
    """产出 [(章节标题, 段落, 句子)]，保留段落边界以便按段标主题。"""
    _ensure_ready()
    title_map = {c.index: (c.title or "正文") for c in model.chapters}
    units: list[tuple[str, str, str]] = []
    for p in model.paragraphs:
        if p.kind in ("heading", "table"):
            continue
        para = (p.text or "").strip()
        if len(para) < 12:
            continue
        ch = title_map.get(p.chapter, "正文")[:20] or "正文"
        for sent in split_sentences(para):
            s = sent.strip()
            if len(s) >= _MIN_SENT_CHARS:
                units.append((ch, para, s))
            if len(units) >= _MAX_SENTS:
                return units
    return units


def _progress_bucket(pos: int, total: int) -> str:
    b = min(_PROGRESS_BUCKETS - 1, int(pos / max(1, total) * _PROGRESS_BUCKETS))
    return f"{b*10}-{(b+1)*10}%"


# ---------------------------------------------------------------- D1 句子画像

def _kw_weight(ctx: dict) -> dict[str, float]:
    return {k["word"]: float(k.get("score") or 1.0)
            for k in ((ctx or {}).get("keywords") or {}).get("top") or []}


def sentence_profile_set(model: DocumentModel, ctx: dict) -> RecordSet | None:
    units = _iter_units(model)
    if len(units) < 12:
        return None
    scorers = _topic_scorers((ctx or {}).get("topics") or [])
    kw = _kw_weight(ctx)
    total_chars = sum(len(s) for _c, _p, s in units) or 1

    rows: list[dict] = []
    pos = 0
    _topic_cache: dict[str, str] = {}
    for ch, para, sent in units:
        if para not in _topic_cache:
            _topic_cache[para] = _dominant_topic(para, scorers)
        topic = _topic_cache[para]
        score = round(sentence_score(sent), 3)
        func = _FUNC_FALLBACK
        for name, pat in _FUNC_RULES:
            if pat.search(sent):
                func = name
                break
        # 信息密度：句中命中的关键词权重之和，衡量"这句有多少实质内容"
        density = round(sum(kw.get(w, 0.0) for w in set(tokenize(sent)) & kw.keys()), 3)
        rec = {
            "所在章节": ch,
            "论述功能": func,
            "情感": _sent_label(score),
            "情感分": score,
            "数据句": "是" if re.search(r"\d", sent) else "否",
            "信息密度": density,
            "进度": _progress_bucket(pos, total_chars),
        }
        if topic:
            rec["主导主题"] = topic
        rows.append(rec)
        pos += len(sent)

    if len(rows) < 12:
        return None
    cols = ["所在章节", "论述功能", "情感", "情感分", "数据句", "信息密度", "进度"]
    if any("主导主题" in r for r in rows):
        cols.insert(4, "主导主题")
    rs = RecordSet(
        name="句子画像（逐句标注：功能 × 情感 × 主题 × 位置）",
        source="text-units",
        columns=cols,
        rows=rows,
        note=f"由 {len(rows)} 个句子标注而成，每句一条记录；"
             f"维度来自自然语言处理标注而非原文表格",
        # 「论述功能/情感/数据句」是**我们给句子贴的标签**，「情感分/信息密度/进度」
        # 是由这些标签派生的量。把它们做成图，回答的是"这份文档怎么写"，
        # 不是"文档讲了什么"——只要文档里还有内容层记录集，它们就该让位。
        # 「主导主题」「所在章节」是内容维度，不在此列。
        meta_cols=["论述功能", "情感", "数据句", "情感分", "信息密度", "进度",
                   "主导主题", "位置"],
    )
    _profile(rs)
    return rs


# ---------------------------------------------------------------- D2 实体提及

def entity_mention_set(model: DocumentModel, ctx: dict) -> RecordSet | None:
    vocab = _build_vocab((ctx or {}).get("entities") or {})
    if not vocab:
        return None
    units = _iter_units(model)
    if not units:
        return None
    total_chars = sum(len(s) for _c, _p, s in units) or 1

    rows: list[dict] = []
    pos = 0
    for ch, _para, sent in units:
        hits = [(name, label) for name, label in vocab.items() if name in sent]
        if not hits:
            pos += len(sent)
            continue
        score = sentence_score(sent)
        lab = _sent_label(score)
        prog = _progress_bucket(pos, total_chars)
        # 长实体吞掉短实体：句中同时出现"浙江大学"和"大学"只算前者
        hits.sort(key=lambda x: -len(x[0]))
        kept: list[tuple[str, str]] = []
        for name, label in hits:
            if not any(name in k[0] for k in kept):
                kept.append((name, label))
        for name, label in kept[:4]:
            rows.append({
                "实体": name,
                "实体类型": label,
                "情感": lab,
                "所在章节": ch,
                "进度": prog,
            })
        pos += len(sent)

    # 只出现一次的实体不构成"维度"，只会把排名图打散，先滤掉
    freq = Counter(r["实体"] for r in rows)
    rows = [r for r in rows if freq[r["实体"]] >= 2]
    if len(rows) < 8:
        return None
    rs = RecordSet(
        name="实体提及（实体 × 类型 × 情感 × 出处）",
        source="text-entities",
        columns=["实体", "实体类型", "情感", "所在章节", "进度"],
        rows=rows,
        note=f"从正文中定位到 {len(rows)} 次实体提及（已滤去只出现 1 次的实体），每次提及一条记录",
        # 「情感」是我们对提及的判断、「进度」是它在文中的位置，都是元维度；
        # 「实体」「实体类型」「所在章节」是内容维度。
        meta_cols=["情感", "进度"],
    )
    _profile(rs)
    return rs


# ---------------------------------------------------------------- D3 事件时间线

def _event_category(sent: str) -> str:
    for name, pat in _EVENT_RULES:
        if pat.search(sent):
            return name
    return _EVENT_FALLBACK


def _subject_after(right: str, vocab: dict[str, str]) -> str:
    """时间词右侧找主体。

    "元鼎六年（前111年）设置敦煌郡" 的主语在时间后面，
    只看左边就只能记成"未指明"，时间线会失去一半信息量。
    """
    for name, _label in vocab.items():
        if name in right:
            return name
    for w, flag in posseg_cut(right):
        if flag in ("ns", "nt", "nr") and len(w) >= 2:
            return w
    return ""


def _topic_before(sent: str, pos: int) -> str:
    """时间词之前若是「话题 + 属性枚举」结构，取**最左边**那个片段作主语。

    中文简历/公示的标准句式是：

        王雄文，男，汉族，1975年10月生，省委党校研究生，…

    时间词左边有 3 个逗号片段，真正的主题是第一个（人名），后两个是属性值。
    `_pick_subject` 取的是"最右边的名词段"，于是把「汉族」当成事件主体 ——
    24 行记录里 5 行的主体变成民族，时间线图就成了「各民族出生年份分布」，
    而图标题写的是「记录数随时期的变化」。

    判据只依赖中文话题句的结构，不依赖词表：
    ① 时间词前至少有两段逗号片段（一段就分不清是"话题"还是"状语"）；
    ② 第一段 2–8 字、不含数字、本身不是时间词。
    任一条件不满足就返回空串，交回原来的逻辑。
    """
    head = sent[:pos]
    segs = [s.strip() for s in re.split(r"[，,]", head) if s.strip()]
    if len(segs) < 2:
        return ""
    first = segs[0]
    if not (2 <= len(first) <= 8):
        return ""
    if re.search(r"\d", first):
        return ""
    if _TIME_PAT.search(first) or _TIME_PAT_LOOSE.search(first):
        return ""
    return first


def event_timeline_set(model: DocumentModel, ctx: dict) -> RecordSet | None:
    vocab = _build_vocab((ctx or {}).get("entities") or {})
    rows: list[dict] = []
    seen: set[str] = set()
    for ch, _para, sent in _iter_units(model):
        m = _TIME_PAT.search(sent)
        if m:
            year = m.group(2)
            period = f"{year}-{int(m.group(3)):02d}" if m.group(3) else year
            if m.group(1):                     # 公元前统一标注，避免与公元后年份混排
                period = f"公元前{year}"
        else:
            m2 = _TIME_PAT_LOOSE.search(sent)
            if not m2:
                continue
            period = m2.group(1)
        # 统一用实际命中的那个 match：走 LOOSE 分支时 m 仍是 None，
        # 用它算 start/end 会直接 AttributeError（这个 bug 一直潜伏着，
        # 过去主体总能抽出一串碎片、`if not subj` 很少为真，所以没暴露）。
        mt = m if m is not None else m2
        # 先试「话题句」结构（人名，男，汉族，1975年生），再走通用抽取。
        # 顺序不能反：通用抽取在属性枚举句里必然抓到最右边那个属性值。
        subj = _topic_before(sent, mt.start())
        _st = _subject_type(subj, vocab) if subj else "其他"
        if not subj:
            left = sent[: mt.start()] or sent
            subj, _st = _pick_subject(left[-16:], vocab)
        if not subj:
            subj, _st = _subject_after(sent[mt.end(): mt.end() + 16], vocab), "其他"
        cat = _event_category(sent)
        key = f"{period}|{subj}|{cat}"
        if not subj:
            # 主体未指明时，同一时期同一类别的多条事件会挤进同一个键而被整体丢掉
            # （实测事件时间线时期召回 0.34 → 0.28）。它们本来就是不同的事件，
            # 用句子指纹区分才合理。
            key = f"{period}|未指明|{cat}|{sent[:30]}"
        if key in seen:
            continue
        seen.add(key)
        rows.append({
            "时期": period,
            "主体": subj or "（未指明）",
            "事件类别": cat,
            "所在章节": ch,
        })

    if len(rows) < 4:
        return None
    rs = RecordSet(
        name="事件时间线（时期 × 主体 × 事件类别）",
        source="text-events",
        columns=["时期", "主体", "事件类别", "所在章节"],
        rows=rows,
        note=f"从含时间表达式的句子中还原 {len(rows)} 个事件",
    )
    _profile(rs)
    return rs


# ---------------------------------------------------------------- 汇总

def build_text_recordsets(model: DocumentModel, ctx: dict) -> list[RecordSet]:
    """文本原生三表；任一张表信息量不足就自动不出，不留空图。

    事件表的门槛比另两张低：一份文档里带明确纪年的事件本来就不会多，
    7 个已足够画时间线，按句子表的门槛（8）会把短文档的时间线全部砍掉。
    """
    floors = {"sentence_profile_set": 12, "entity_mention_set": 8,
              "event_timeline_set": 4, "stance_scale_set": 6}
    out: list[RecordSet] = []
    for fn in (sentence_profile_set, entity_mention_set, event_timeline_set, stance_scale_set):
        try:
            rs = fn(model, ctx)
        except Exception:
            rs = None
        if rs and len(rs.rows) >= floors.get(fn.__name__, 8):
            out.append(rs)
    return out
