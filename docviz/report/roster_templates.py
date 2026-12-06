"""分析场景：这份名单要回答什么，而不是一包勾选。

每个场景带重点问题、图表优先级、要淡化的说法和摘要口径。
自定义识别可以问模型，但列名仍必须在用户原文里出现；失败则用规则。
"""

from __future__ import annotations

import re

from .briefs import apply_brief
from .options import default_options

ROSTER_AXES: tuple[str, ...] = (
    "school", "region", "hot", "by_type", "disc_keywords", "pairs", "policy_gap",
)

_ALL_MODULES = ["summary", "charts", "metrics", "evidence", "structure"]


def _scene(
    id: str,
    label: str,
    main_question: str,
    focus_questions: list[str],
    priority_outputs: list[str],
    de_emphasize: list[str],
    de_emphasize_axes: list[str],
    summary_tone: str,
    roster_intent: list[str],
    column_map: dict,
    requirements: str,
) -> dict:
    return {
        "id": id,
        "label": label,
        "main_question": main_question,
        "focus_questions": list(focus_questions),
        "priority_outputs": list(priority_outputs),
        "de_emphasize": list(de_emphasize),
        "de_emphasize_axes": list(de_emphasize_axes),
        "summary_tone": summary_tone,
        "roster_intent": list(roster_intent),
        "column_map": dict(column_map),
        "requirements": requirements,
        "default_modules": list(_ALL_MODULES),
    }


ROSTER_TEMPLATES: tuple[dict, ...] = (
    _scene(
        "provincial_ss_draft", "省社科拟立项",
        "本省这份拟立项名单，单位、类别和研究方向各是什么格局？",
        ["本省哪些单位立项最多？", "重大、重点、一般、青年各占多少？", "题名和学科在研究什么？"],
        ["school", "by_type", "hot", "disc_keywords"],
        ["不讲全国均衡", "不堆共现"],
        ["pairs", "policy_gap"],
        "本省拟立项格局与研究方向",
        ["school", "region", "hot", "by_type", "disc_keywords"],
        {"unit": "依托单位", "type": "项目类别", "discipline": "学科分类", "title": "项目名称"},
        "按单位排名，看类别、学科与题名热点；不要共现",
    ),
    _scene(
        "nssfc_annual", "国社科年度立项",
        "全国立项的竞争格局和学科结构是什么？",
        ["哪些高校拿下更多项目？", "重点、一般、青年差在哪？", "学科是否集中？"],
        ["school", "by_type", "disc_keywords", "hot"],
        ["不单看某一个省", "不展开政策空白长表"],
        ["region", "policy_gap", "pairs"],
        "全国竞争格局与学科结构",
        ["school", "region", "hot", "by_type", "disc_keywords"],
        {"unit": "工作单位", "type": "项目类别", "discipline": "学科分类", "title": "项目名称"},
        "按单位与类别看全国竞争，再看学科结构与题名热点",
    ),
    _scene(
        "nssfc_west", "国社科西部项目",
        "西部专项覆盖有多广、集中在谁？",
        ["覆盖了哪些地区？", "是否集中在少数高校？", "题名在关注什么？"],
        ["region", "school", "hot"],
        ["首页不先排全国总量"],
        ["policy_gap", "pairs", "disc_keywords"],
        "西部专项的覆盖与集中度",
        ["region", "school", "hot", "by_type"],
        {"unit": "工作单位", "type": "项目类别", "discipline": "学科分类", "title": "项目名称"},
        "先看地域覆盖和集中度，再看单位与题名",
    ),
    _scene(
        "moe_plan_youth", "教育部人文社科·规划青年自筹",
        "规划、青年和自筹项目在高校之间如何分布？",
        ["哪些高校项目更多？", "规划、青年、自筹怎么分？", "题名热点是什么？"],
        ["school", "by_type", "hot"],
        ["不讲边疆均衡", "不展开政策空白"],
        ["region", "policy_gap", "pairs", "disc_keywords"],
        "高校项目结构与研究主题",
        ["school", "by_type", "hot", "region"],
        {"unit": "学校名称", "type": "项目类别", "title": "项目名称"},
        "按学校与项目类别对比，看题名热点",
    ),
    _scene(
        "moe_special_border", "教育部专项与边疆",
        "边疆和专项名单覆盖是否均衡？",
        ["专项落在哪些地区？", "各类专项是否均衡？", "是否集中在少数学校？"],
        ["region", "by_type", "school"],
        ["不把全国高校总榜放在首页", "不铺学科词云"],
        ["hot", "disc_keywords", "policy_gap", "pairs"],
        "专项覆盖与区域均衡",
        ["region", "by_type", "school"],
        {"unit": "学校名称", "type": "项目类别", "title": "项目名称"},
        "先看地域与专项类别，再看学校是否集中",
    ),
    _scene(
        "case_or_merge", "案例入选 / 经管合并表",
        "入选结构，或多份来源合并后怎么对照？",
        ["集中在哪些单位？", "类别或来源如何对照？", "若有学科，结构差在哪？"],
        ["school", "by_type", "disc_keywords"],
        ["弱化题名词云", "不展开政策空白"],
        ["hot", "policy_gap", "pairs"],
        "入选结构 / 多来源合并对照",
        ["school", "by_type", "disc_keywords", "region"],
        {},
        "按单位与类别汇总；有学科再对照，不看题名词云",
    ),
    _scene(
        "custom", "自定义",
        "按你的描述决定这份名单先回答什么。",
        ["你关心的问题是什么？", "哪些图应该靠前？", "哪些说法不要展开？"],
        list(ROSTER_AXES),
        [],
        [],
        "按描述看这份名单",
        list(ROSTER_AXES),
        {},
        "",
    ),
)

_BY_ID = {item["id"]: item for item in ROSTER_TEMPLATES}


def scene_by_id(sid: str) -> dict | None:
    item = _BY_ID.get(sid or "")
    return dict(item) if item else None


def public_roster_templates() -> list[dict]:
    """给 /api/config 的副本，不含密钥。"""
    out = []
    for item in ROSTER_TEMPLATES:
        out.append({k: (list(v) if isinstance(v, list) else dict(v) if isinstance(v, dict) else v)
                    for k, v in item.items()})
    return out


def sanitize_scenario(raw: dict | None) -> dict:
    """收成报告能用的场景字段。未知轴丢掉。"""
    if not isinstance(raw, dict):
        return {}
    pri = []
    for item in raw.get("priority_outputs") or []:
        key = str(item or "").strip()
        if key in ROSTER_AXES and key not in pri:
            pri.append(key)
    focus = []
    for q in raw.get("focus_questions") or []:
        if isinstance(q, str) and q.strip():
            focus.append(q.strip()[:80])
        if len(focus) >= 3:
            break
    de = []
    for line in raw.get("de_emphasize") or []:
        if isinstance(line, str) and line.strip():
            de.append(line.strip()[:40])
    de_axes = []
    for item in raw.get("de_emphasize_axes") or []:
        key = str(item or "").strip()
        if key in ROSTER_AXES and key not in de_axes:
            de_axes.append(key)
    modules = []
    for mid in raw.get("default_modules") or []:
        if isinstance(mid, str) and mid.strip() in _ALL_MODULES and mid not in modules:
            modules.append(mid.strip())
    return {
        "id": str(raw.get("id") or "")[:40],
        "label": str(raw.get("label") or "")[:32],
        "main_question": str(raw.get("main_question") or "")[:80],
        "focus_questions": focus,
        "priority_outputs": pri,
        "de_emphasize": de[:4],
        "de_emphasize_axes": de_axes,
        "summary_tone": str(raw.get("summary_tone") or "")[:40],
        "default_modules": modules,
        "requirements": str(raw.get("requirements") or "")[:1000],
    }


_CONCL_AXIS = {
    "单位格局": "school",
    "地域格局": "region",
    "研究关注的空间": "region",
    "研究热点": "hot",
    "学科结构": "disc_keywords",
    "学科指纹": "disc_keywords",
    "类别结构": "by_type",
    "读者关注": "_focus",
    "关注对象": "_biz",
    "变化": "_biz",
    "空白领域": "_biz",
}


def _ready(roster: dict, key: str) -> bool:
    if key == "school":
        return bool((roster.get("school") or {}).get("top") or (roster.get("school") or {}).get("total"))
    if key == "region":
        return bool((roster.get("region") or {}).get("regions") or (roster.get("research_regions") or {}).get("regions"))
    if key == "hot":
        return bool((roster.get("hot") or {}).get("top"))
    if key == "by_type":
        return bool(roster.get("by_type"))
    if key == "disc_keywords":
        return bool(roster.get("disc_keywords"))
    if key == "pairs":
        return bool((roster.get("pairs") or {}).get("top"))
    if key == "policy_gap":
        return bool((roster.get("policy_gap") or {}).get("directions"))
    return False


def emphasize_roster(roster: dict, scenario: dict | None) -> dict:
    """按场景重排章节和结论。弱化轴从报告里拿掉，不再只排到末尾变淡。"""
    if not isinstance(roster, dict) or not roster:
        return roster
    sc = sanitize_scenario(scenario or {})
    if not any(sc.get(k) for k in ("id", "priority_outputs", "summary_tone", "requirements", "de_emphasize", "de_emphasize_axes")):
        return roster
    out = dict(roster)
    priority = list(sc.get("priority_outputs") or [])
    de_axes = set(sc.get("de_emphasize_axes") or [])
    present: list[str] = []
    for key in priority + [a for a in ROSTER_AXES if a not in priority]:
        if key not in present and _ready(out, key):
            present.append(key)
    head = [k for k in present if k not in de_axes]
    order = head
    out["section_order"] = order
    out["section_rank"] = {key: i + 2 for i, key in enumerate(order)}
    out["scenario"] = sc
    hide_keys = {
        "school": ("school",),
        "region": ("region", "research_regions"),
        "hot": ("hot",),
        "by_type": ("by_type",),
        "disc_keywords": ("disc_keywords",),
        "pairs": ("pairs",),
        "policy_gap": ("policy_gap",),
    }
    for ax in de_axes:
        if ax in head:
            continue
        for key in hide_keys.get(ax, (ax,)):
            out.pop(key, None)
    conclusions = list(out.get("conclusions") or [])

    def _ckey(item: dict) -> int:
        title = str(item.get("title") or "")
        early = {"读者关注": -4, "关注对象": -3, "变化": -2, "空白领域": -1}
        if title in early:
            return early[title]
        axis = _CONCL_AXIS.get(title)
        if axis in order:
            return order.index(axis)
        return len(order) + 1

    if conclusions:
        kept = []
        for item in conclusions:
            axis = _CONCL_AXIS.get(str(item.get("title") or ""))
            if axis and axis in de_axes and axis not in order:
                continue
            kept.append(item)
        if order:
            kept = sorted(kept, key=_ckey)
        out["conclusions"] = kept
    return out


def roster_overview(roster: dict) -> str:
    """摘要第一句用场景口径，后面只跟优先轴上的数字。"""
    sc = roster.get("scenario") or {}
    order = list(roster.get("section_order") or [])
    if not order:
        order = [a for a in ("school", "region", "hot", "by_type", "disc_keywords") if _ready(roster, a)]
    if roster.get("short_roster"):
        attn = ((roster.get("business_findings") or {}).get("attention") or {})
        text = str(attn.get("text") or attn.get("summary") or "").strip()
        if text:
            return text if text.endswith("。") else text + "。"
    bits: list[str] = []
    tone = str(sc.get("summary_tone") or "").strip()
    focus_line = _focus_overview_line(roster)
    if focus_line:
        bits.append(focus_line)
    elif tone:
        bits.append(tone)
    findings = roster.get("business_findings") if isinstance(roster.get("business_findings"), dict) else {}
    change = findings.get("change") or {}
    if change.get("has_comparison") and change.get("summary"):
        bits.append(str(change["summary"]).rstrip("。"))
    for key in order[:3]:
        line = _axis_line(roster, key)
        if line:
            bits.append(line)
    if not bits:
        bits.append("名单专项分析已启用")
    text = "。".join(bits)
    if not text.endswith("。"):
        text += "。"
    return text



def _focus_overview_line(roster: dict) -> str:
    facts = roster.get("focus_facts") or []
    if not facts:
        return ""
    fact = facts[0]
    term = str(fact.get("term") or "").strip()
    total = fact.get("total")
    if not term or total is None:
        return ""
    schools = fact.get("schools") or []
    extra = ""
    if schools:
        extra = f"，较多的是{schools[0].get('name')}（{schools[0].get('count', 0)} 项）"
    return f"与「{term}」相关的有 {total} 项{extra}"

def _axis_line(roster: dict, key: str) -> str:
    if key == "school":
        sc = roster.get("school") or {}
        if not sc:
            return ""
        top = (sc.get("top") or [{}])[0]
        name = top.get("name") or ""
        extra = f"，首位 {name}（{top.get('count', 0)} 项）" if name else ""
        return f"共 {sc.get('total', 0):,} 项，覆盖 {sc.get('distinct', 0):,} 个单位{extra}"
    if key == "region":
        regs = (roster.get("region") or {}).get("regions") or []
        if not regs:
            return ""
        a = regs[0]
        return f"{a.get('region')} 最多（{a.get('count', 0):,} 项）"
    if key == "hot":
        top = (roster.get("hot") or {}).get("top") or []
        if not top:
            return ""
        return "研究热点集中在" + "、".join(x.get("word", "") for x in top[:3] if x.get("word"))
    if key == "by_type":
        rows = roster.get("by_type") or []
        if not rows:
            return ""
        a = rows[0]
        return f"类别上 {a.get('type')} 最多（{a.get('count', 0)} 项）"
    if key == "disc_keywords":
        rows = roster.get("disc_keywords") or []
        if not rows:
            return ""
        a = rows[0]
        return f"学科上 {a.get('discipline')} 最多（{a.get('count', 0)} 项）"
    return ""


_COL_ROLE = (
    ("unit", ("单位", "学校", "院校", "高校")),
    ("type", ("类别", "类型")),
    ("discipline", ("学科",)),
    ("title", ("题名", "题目", "课题", "名称", "姓名", "称号")),
)
_HINT = re.compile(
    r"(?:单位列|类别列|类型列|学科列|题名列|名称列|题目列|列名|列)"
    r"(?:大概|大约)?(?:叫|是|为|用|：|:)\s*"
    r"([^，,。；;\n]{2,48})"
)
_ROLE_HINT = re.compile(
    r"(单位|类别|类型|学科|题名|题目|名称)(?:列|字段)?(?:大概|大约)?(?:叫|是|为|用|：|:)\s*"
    r"[「\"']?([\u4e00-\u9fa5A-Za-z0-9]{2,16})"
)


def _role_of_name(name: str) -> str:
    for role, keys in _COL_ROLE:
        if any(k in name for k in keys):
            return role
    return ""


def _clean_col(raw: str) -> str:
    s = (raw or "").strip().strip("「」\"' ")
    s = re.split(r"[，,。；;\s]", s, maxsplit=1)[0]
    return s[:16]


def hinted_columns(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    if not text:
        return out
    for m in _ROLE_HINT.finditer(text):
        role_word, name = m.group(1), _clean_col(m.group(2))
        role = _role_of_name(role_word) or _role_of_name(name)
        if role and name and name in text and role not in out:
            out[role] = name
    for m in _HINT.finditer(text):
        for part in re.split(r"[、/]", m.group(1)):
            name = _clean_col(part)
            if not name or name not in text:
                continue
            role = _role_of_name(name)
            if role and role not in out:
                out[role] = name
    return out


def _match_scene(text: str) -> dict | None:
    if re.search(r"西部项目|西部专项|国社科西部", text):
        return scene_by_id("nssfc_west")
    if re.search(r"边疆|新疆|西藏|辅导员|专项", text):
        return scene_by_id("moe_special_border")
    if re.search(r"规划基金|青年基金|自筹|规划青年|规划、青年", text):
        return scene_by_id("moe_plan_youth")
    if re.search(r"国社科|国家社科|全国立项|年度立项", text):
        return scene_by_id("nssfc_annual")
    if re.search(r"拟立项|省社科|本省", text):
        return scene_by_id("provincial_ss_draft")
    if re.search(r"案例|入选|合并|经管", text):
        return scene_by_id("case_or_merge")
    return None


def _intent_from_text(text: str) -> list[str]:
    if not text:
        return list(ROSTER_AXES)
    parsed = apply_brief(default_options(), text)
    intent = parsed.get("roster_intent")
    if not intent:
        return list(ROSTER_AXES)
    return [a for a in ROSTER_AXES if a in intent]


def _pack_parse(text: str, *, source: str, scene: dict | None, intent: list[str],
                column_map: dict, label: str, tone: str, priority: list[str],
                focus: list[str], de: list[str], de_axes: list[str],
                requirements: str, main_question: str) -> dict:
    pri = [a for a in priority if a in intent] or [a for a in intent if a not in de_axes]
    return {
        "ok": True,
        "roster_intent": [a for a in ROSTER_AXES if a in intent],
        "column_map": column_map,
        "requirements": (requirements or text or "")[:1000],
        "label": label or "自定义",
        "main_question": main_question[:80],
        "focus_questions": focus[:3],
        "priority_outputs": pri,
        "de_emphasize": de[:4],
        "de_emphasize_axes": [a for a in de_axes if a in ROSTER_AXES],
        "summary_tone": tone[:40] or "按描述看这份名单",
        "source": source,
        "scenario_id": (scene or {}).get("id") or "custom",
    }


def rules_parse(text: str) -> dict:
    """不联网。先对上内置场景，再按「不要 / 只要」收轴；列名只来自点名。"""
    brief = (text or "").strip()[:1000]
    intent = _intent_from_text(brief)
    scene = _match_scene(brief) if brief else None
    if scene:
        # 场景给出优先级和口径；用户明确关掉的轴仍然拿掉。
        base_intent = [a for a in scene["roster_intent"] if a in intent]
        if not base_intent:
            base_intent = [a for a in intent]
        return _pack_parse(
            brief, source="rules", scene=scene, intent=base_intent,
            column_map=hinted_columns(brief),
            label=scene["label"],
            tone=scene["summary_tone"],
            priority=scene["priority_outputs"],
            focus=scene["focus_questions"],
            de=scene["de_emphasize"],
            de_axes=scene["de_emphasize_axes"],
            requirements=brief or scene["requirements"],
            main_question=scene["main_question"],
        )
    return _pack_parse(
        brief, source="rules", scene=None, intent=intent,
        column_map=hinted_columns(brief),
        label="自定义",
        tone="按描述看这份名单",
        priority=[a for a in ROSTER_AXES if a in intent],
        focus=[],
        de=[],
        de_axes=[],
        requirements=brief,
        main_question="按你的描述决定这份名单先回答什么。",
    )


_PARSE_SYSTEM = """你是名单分析场景助手。用户用一两句话描述一份名单要回答的问题。
只输出 JSON，不要解释：
{"label":"","main_question":"","focus_questions":["",""],"priority_outputs":["school"],"de_emphasize":[""],"summary_tone":"","roster_intent":["school"],"column_map":{"unit":"","type":"","discipline":"","title":""},"requirements":""}

priority_outputs 和 roster_intent 只能从这些轴里选：
school 单位、region 地域、hot 题名热点、by_type 类别、disc_keywords 学科、pairs 共现、policy_gap 政策空白。
priority_outputs 是图表先后，靠前的是首页要回答的问题。
summary_tone 不超过 20 字，是摘要开头的口径，不是新事实。
column_map 只填用户原文里出现过的列名，没说的填空字符串，禁止编造。
de_emphasize 用短句写不要展开的说法。
不要预测，不要建议申报。"""


def _ground_columns(raw: dict, text: str) -> dict[str, str]:
    cmap = raw.get("column_map") if isinstance(raw, dict) else None
    if not isinstance(cmap, dict):
        cmap = {}
    out: dict[str, str] = {}
    for key in ("unit", "type", "discipline", "title"):
        val = str(cmap.get(key) or "").strip()[:16]
        if val and val in (text or ""):
            out[key] = val
    return out


def llm_parse(text: str, cfg) -> dict | None:
    """模型组织场景重点。列名对不上原文就丢掉；整段失败则交给规则。"""
    llm = getattr(cfg, "llm", None)
    if not llm or not (llm.base_url and llm.api_key and llm.model):
        return None
    brief = (text or "").strip()[:1000]
    if not brief:
        return None
    try:
        from ..analyzers.llm_extract import chat_json

        out = chat_json(_PARSE_SYSTEM, brief, cfg, temperature=0.0,
                        audit=getattr(cfg, "llm_audit", None))
    except Exception:
        return None
    if not isinstance(out, dict):
        return None
    intent_raw = out.get("roster_intent") or out.get("priority_outputs")
    if not isinstance(intent_raw, list):
        return None
    intent = []
    for item in intent_raw:
        key = str(item or "").strip().lower()
        if key in ROSTER_AXES and key not in intent:
            intent.append(key)
    pri = []
    for item in out.get("priority_outputs") or []:
        key = str(item or "").strip().lower()
        if key in intent and key not in pri:
            pri.append(key)
    if not intent:
        return None
    rules = rules_parse(brief)
    focus = []
    for q in out.get("focus_questions") or []:
        if isinstance(q, str) and q.strip():
            focus.append(q.strip()[:80])
        if len(focus) >= 3:
            break
    de = []
    for line in out.get("de_emphasize") or []:
        if isinstance(line, str) and line.strip():
            de.append(line.strip()[:40])
    tone = str(out.get("summary_tone") or "").strip()[:40] or rules["summary_tone"]
    label = str(out.get("label") or "").strip()[:16] or "自定义"
    req = str(out.get("requirements") or "").strip()[:1000] or brief
    question = str(out.get("main_question") or "").strip()[:80] or rules["main_question"]
    return _pack_parse(
        brief, source="llm", scene=None, intent=intent,
        column_map=_ground_columns(out, brief),
        label=label, tone=tone, priority=pri or intent,
        focus=focus or rules["focus_questions"],
        de=de or rules["de_emphasize"],
        de_axes=rules["de_emphasize_axes"],
        requirements=req, main_question=question,
    )
