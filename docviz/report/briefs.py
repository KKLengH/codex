"""Bounded, deterministic natural-language report preferences (no model calls).
Free-form writing commands are acknowledged as unsupported, never treated as facts.
"""
from __future__ import annotations
import re

MAX_BRIEF_CHARS = 1000
MODULE_NAMES = {"summary":"摘要","metrics":"关键指标","charts":"图表","evidence":"原文证据","structure":"文档结构"}
_AXIS_ORDER = ("school", "region", "hot", "by_type", "disc_keywords", "pairs", "policy_gap")
_AXIS_LABEL = {
    "school": "单位排名", "region": "地域", "hot": "题名热点", "by_type": "类别对比",
    "disc_keywords": "学科关键词", "pairs": "共现", "policy_gap": "政策空白",
}

def _axes_in(text: str) -> list[str]:
    """从一句中文里认出名单分析轴。按原文出现顺序返回，长说法优先。"""
    t = text or ""
    hits: list[tuple[int, str]] = []

    def add(axis: str, pos: int) -> None:
        if pos < 0:
            return
        if any(a == axis for _, a in hits):
            return
        hits.append((pos, axis))

    def first(*pats: str) -> int:
        found = -1
        for pat in pats:
            m = re.search(pat, t)
            if m and (found < 0 or m.start() < found):
                found = m.start()
        return found

    add("school", first(r"单位排名|学校排名|高校排名|按单位|看单位|院校排名", r"单位|学校|高校"))
    add("region", first(r"地域|省份|地区分布|区域格局|区域分布"))
    add("disc_keywords", first(r"学科热点|学科关键词|分学科|看学科|学科"))
    hot_pos = first(r"题名热点|研究热点|热词")
    if hot_pos < 0 and "热点" in t and "学科热点" not in t:
        hot_pos = t.find("热点")
    add("hot", hot_pos)
    add("by_type", first(r"类别对比|项目类别|按类别", r"青年项目|青年基金|青年占比|项目占比|类别占比|类型占比"))
    if not any(a == "by_type" for _, a in hits) and re.search(r"类别", t) and "学科" not in t:
        add("by_type", t.find("类别"))
    add("pairs", first(r"共现"))
    add("policy_gap", first(r"政策空白|研究空白|政策"))
    hits.sort()
    return [axis for _, axis in hits]


def apply_brief(options: dict, brief: str) -> dict:
    if not isinstance(brief,str): raise ValueError("生成要求必须是文字")
    brief=brief.strip()
    if len(brief)>MAX_BRIEF_CHARS: raise ValueError(f"生成要求最多 {MAX_BRIEF_CHARS} 字")
    if not brief: return {**options,"user_brief":"","brief_applied":[],"brief_unapplied":[]}
    out={**options,"modules":list(options["modules"])}
    applied=[]; remaining=brief
    def take(pattern, fn, label):
        nonlocal remaining
        m=re.search(pattern,remaining)
        if m: fn(m);applied.append(label);remaining=(remaining[:m.start()]+remaining[m.end():]).strip(' ，,;；。')
    take(r'(深色|暗色)(主题|风格|模式)?',lambda m: out.update(theme='dark'),'深色主题')
    take(r'(商务|蓝色)(主题|风格)?',lambda m: out.update(theme='business'),'商务主题')
    take(r'(纸感|纸张|浅色)(主题|风格|模式)?',lambda m: out.update(theme='paper'),'纸感主题')
    take(r'(紧凑|简洁)(排版|密度|图表|布局)?',lambda m: out.update(density='compact'),'紧凑排版')
    take(r'(详细|详尽)(排版|密度|图表|布局)?',lambda m: out.update(density='detailed'),'详尽排版')
    take(r'(均衡|标准)(排版|密度|图表|布局)',lambda m: out.update(density='balanced'),'均衡排版')
    take(r'(不要|去掉|隐藏|不显示|无需)(数据)?图表',lambda m: out.update(modules=[x for x in out['modules'] if x!='charts']),'隐藏图表')
    take(r'(不要|去掉|隐藏|不显示|无需)(摘要|总结)',lambda m: out.update(modules=[x for x in out['modules'] if x!='summary']),'隐藏摘要')
    take(r'(不要|去掉|隐藏|不显示|无需)(关键)?指标(卡)?',lambda m: out.update(modules=[x for x in out['modules'] if x!='metrics']),'隐藏关键指标')
    take(r'(不要|去掉|隐藏|不显示|无需)(章节|结构)',lambda m: out.update(modules=[x for x in out['modules'] if x!='structure']),'隐藏文档结构')
    take(r'(不要|去掉|隐藏|不显示|无需)(证据|原句)',lambda m: out.update(show_evidence=False),'默认收起原文证据')
    take(r'(展开|显示)(原文)?证据',lambda m: out.update(show_evidence=True),'展开原文证据')
    # Explicit principal modules move to the front, keeping existing custom order.
    for word,target in [('图表','charts'),('摘要','summary'),('指标','metrics'),('证据','evidence'),('结构','structure')]:
        m=re.search(word+r'(放|排|移)?(到|在)?(最前|前面|优先|开头)',remaining)
        if m:
            out['modules']=[target]+[x for x in out['modules'] if x!=target] if target in out['modules'] else out['modules']
            applied.append(word+'优先');remaining=(remaining[:m.start()]+remaining[m.end():]).strip(' ，,;；。')
    m=re.search(r'(只要|仅保留|只保留|仅显示|只显示)(.+)',remaining)
    if m:
        raw=m.group(2)
        # 「只要单位排名」是名单轴，不是内容模块。模块词一个都没有时留给下面的轴解析。
        _mod_hit = any(w in raw for w in ('图表', '指标', '摘要', '总结', '证据', '原句', '章节', '结构'))
        if _axes_in(raw) and not _mod_hit:
            m = None
    if m:
        raw=m.group(2)
        picks=[x for x in options['modules'] if ((x=='charts' and ('图表' in raw or '图' in raw)) or (x=='metrics' and '指标' in raw) or (x=='summary' and ('摘要' in raw or '总结' in raw)) or (x=='evidence' and ('证据' in raw or '原句' in raw)) or (x=='structure' and ('章节' in raw or '结构' in raw)))]
        out['modules']=picks or ['summary']
        applied.append('仅保留：'+'、'.join(MODULE_NAMES[x] for x in out['modules']))
        if not picks:
            out['brief_unapplied']=['未识别要保留的模块，已保留摘要；请改用「只要摘要、图表和证据」等明确名称。']
        remaining=(remaining[:m.start()]+remaining[m.end():]).strip(' ，,;；。')
    # 名单分析轴：按单位排名 / 看学科热点 / 不要共现。不调用模型。
    _NEG = r'(不要|去掉|隐藏|不显示|无需|别看|少谈|不谈|别谈|少写|不写|略过)'
    neg_axes: list[str] = []
    hide_topics: list[str] = list(out.get("hide_topics") or [])
    for m in re.finditer(_NEG + r'([^，。；\n]{0,16})', remaining):
        chunk = m.group(2)
        for ax in _axes_in(chunk):
            if ax not in neg_axes:
                neg_axes.append(ax)
        if re.search(r'经费|金额|预算|资助额度', chunk):
            if '经费' not in hide_topics:
                hide_topics.append('经费')
                applied.append('少谈：经费')
    only_m = re.search(r'(只要|仅看|只看|仅分析|只分析|只保留)([^。]+)', remaining)
    only_axes = _axes_in(only_m.group(2)) if only_m else []
    positive_src = re.sub(r'(不要|去掉|隐藏|不显示|无需|别看)[^，。；\n]{0,16}', ' ', remaining)
    if only_m:
        positive_src = positive_src[:only_m.start()] + positive_src[only_m.end():]
    pos_axes = _axes_in(positive_src)
    touched = bool(neg_axes or only_axes or pos_axes)
    if touched:
        base = out.get('roster_intent')
        current = list(_AXIS_ORDER if not base else base)
        if only_axes:
            current = [a for a in _AXIS_ORDER if a in only_axes and a not in neg_axes]
            applied.append('仅分析：' + '、'.join(_AXIS_LABEL[a] for a in current))
        else:
            current = [a for a in current if a not in neg_axes]
            for a in pos_axes:
                if a not in neg_axes and a not in current:
                    current.append(a)
            if neg_axes:
                applied.append('关闭：' + '、'.join(_AXIS_LABEL[a] for a in neg_axes))
            if pos_axes:
                applied.append('关注：' + '、'.join(_AXIS_LABEL[a] for a in pos_axes if a not in neg_axes))
        out['roster_intent'] = current
        if only_m:
            remaining = (remaining[:only_m.start()] + remaining[only_m.end():]).strip(' ，,;；。')
        remaining = re.sub(_NEG + r'[^，。；\n]{0,16}', ' ', remaining)
        for pat in (r'单位排名|学校排名|高校排名|按单位|看单位',
                    r'学科热点|学科关键词|分学科|看学科',
                    r'题名热点|研究热点|热词|热点',
                    r'类别对比|项目类别|按类别',
                    r'地域|省份',
                    r'共现', r'政策空白|研究空白|政策',
                    r'单位|学校|高校|学科|类别'):
            remaining = re.sub(pat, ' ', remaining)
        remaining = re.sub(r'[按看查以及和与]', ' ', remaining)
        remaining = remaining.strip(' ，,;；。')
    # 图类型与残留语：识别柱状图/热力图等，未应用只报吃不掉的短语，不再整段原文标红。
    wanted = list(out.get("wanted_charts") or [])
    for pat, kind, label in (
        (r"热力图", "heatmap", "热力图"),
        (r"纵向柱状图|纵向柱状|竖向柱状图|竖向柱状|直立柱状", "bar-v", "纵向柱状图"),
        (r"横向柱状图|横向柱状|横向条形图|条形图", "bar-h", "横向柱状图"),
        (r"柱状图", "bar", "柱状图"),
        (r"饼状图|饼图|环形图|圆环图", "donut", "饼/环形图"),
        (r"词云图|词云", "wordcloud", "词云"),
        (r"折线图|折线", "line", "折线图"),
    ):
        if re.search(pat, remaining):
            if kind not in wanted:
                wanted.append(kind)
            applied.append("图：" + label)
            remaining = re.sub(pat, " ", remaining)
    if wanted:
        out["wanted_charts"] = wanted
    remaining = re.sub(
        r"请|重点|给出|并|做|一张|另外|画|结论|谈|分布|对比|各|先看|再看|是否|集中|立项|专项|先|再",
        " ",
        remaining,
    )
    remaining = re.sub(
        r"青年项目|青年基金|青年占比|项目占比|类别占比|类型占比",
        " ",
        remaining,
    )
    remaining = re.sub(r"经费|金额|预算|资助额度", " ", remaining)
    remaining = re.sub(r"\s+", " ", remaining).strip(" ，,;；。")
    residual = re.sub(r"[\s，,;；。！？!、]", "", remaining)
    if len(residual) <= 2:
        residual = ""
        remaining = ""
    # 把原话写入场景，供叙述模型调整侧重点；认出来的轴同时改 priority。
    sc = dict(out.get("scenario") or {})
    if only_axes or pos_axes:
        pri = list(only_axes or pos_axes)
        for axis in list(sc.get("priority_outputs") or []) + list(_AXIS_ORDER):
            if axis not in pri and axis not in neg_axes:
                pri.append(axis)
        sc["priority_outputs"] = pri
    if neg_axes:
        de_axes = [a for a in (sc.get("de_emphasize_axes") or []) if a in _AXIS_ORDER]
        for axis in neg_axes:
            if axis not in de_axes:
                de_axes.append(axis)
        sc["de_emphasize_axes"] = de_axes
    if hide_topics:
        des = [str(x) for x in (sc.get("de_emphasize") or []) if str(x).strip()]
        for topic in hide_topics:
            phrase = topic + "对比与金额"
            if phrase not in des and topic not in des:
                des.append(phrase)
        sc["de_emphasize"] = des[:6]
        out["hide_topics"] = hide_topics
    sc["requirements"] = brief
    out["scenario"] = sc
    if brief and "原话已交给模型调整报告侧重点" not in applied:
        applied.append("原话已交给模型调整报告侧重点")
    # 剩余短语已转交给模型，不再当「未识别要求」标红。
    unapplied = []
    out.update(user_brief=brief, brief_applied=applied, brief_unapplied=unapplied)
    return out

def filter_findings_by_topics(findings: list, topics: list[str] | None) -> list:
    """Hide charts whose title/dimension mentions a user-deemphasized topic such as 经费."""
    keys = [str(t).strip() for t in (topics or []) if str(t).strip()]
    if not keys:
        return list(findings or [])
    kept = []
    for item in findings or []:
        if not isinstance(item, dict):
            kept.append(item)
            continue
        chart = item.get("chart") if isinstance(item.get("chart"), dict) else {}
        blob = "".join([
            str(item.get("title") or ""),
            str(item.get("dim") or ""),
            str(item.get("claim") or ""),
            str(chart.get("unit") or ""),
        ])
        if any(key in blob for key in keys):
            continue
        kept.append(item)
    return kept
