"""名单报告的业务发现：该关注谁、有无变化、有何空白。

在已有结构结论（单位、类别、热点、学科）之上做增量补充，
并去掉没有信息量的维度（例如几乎全是同一个省的地域格局）。
不替换整份报告的叙述模型。
"""
from __future__ import annotations

import re
from collections import Counter

_YEAR_EXACT = re.compile(r"^(?:19|20)\d{2}(?:年|年度)?$")
_YEAR_FIND = re.compile(r"(?:19|20)\d{2}")

_SS_TYPES = (
    ("重大", "重大项目"),
    ("重点", "重点项目"),
    ("一般", "一般项目"),
    ("青年", "青年项目"),
    ("后期资助", "后期资助项目"),
)

_BIZ_TITLES = ("关注对象", "变化", "空白领域")
_DROP_TITLES = {
    "region": ("地域格局",),
    "research_regions": ("研究关注的空间",),
    "by_type": ("类别结构",),
    "disc_keywords": ("学科结构", "学科指纹"),
}
_HIDE_KEYS = {
    "region": ("region",),
    "research_regions": ("research_regions",),
    "by_type": ("by_type",),
    "disc_keywords": ("disc_keywords",),
}


def extract_year(value) -> int | None:
    s = str(value or "").strip()
    if not _YEAR_EXACT.match(s):
        return None
    m = _YEAR_FIND.search(s)
    return int(m.group(0)) if m else None


def infer_year_column(columns, rows) -> str:
    """列值大多是 2024 / 2024年 时才当成年份列，避免误伤批准号。"""
    rows = list(rows or [])
    if not rows:
        return ""
    best, best_score = "", 0.0
    for col in columns or []:
        vals = [str(r.get(col, "")).strip() for r in rows]
        filled = [v for v in vals if v]
        if len(filled) < 2:
            continue
        hits = sum(1 for v in filled if extract_year(v) is not None)
        score = hits / len(filled)
        if score >= 0.8 and score > best_score:
            best, best_score = str(col), score
    return best


def year_profile(rs, year_col: str) -> dict:
    rows = list(getattr(rs, "rows", []) or [])
    if not rows or year_col not in (getattr(rs, "columns", []) or []):
        return {}
    counts: Counter = Counter()
    unknown = 0
    for row in rows:
        year = extract_year(row.get(year_col, ""))
        if year:
            counts[year] += 1
        elif str(row.get(year_col, "")).strip():
            unknown += 1
    if not counts:
        return {}
    years = [{"year": y, "count": c} for y, c in sorted(counts.items())]
    out = {
        "source_col": year_col,
        "years": years,
        "unknown": unknown,
        "distinct": len(years),
        "has_comparison": len(years) >= 2,
    }
    if len(years) >= 2:
        first, last = years[0], years[-1]
        out["first"] = first
        out["last"] = last
        out["peak"] = max(years, key=lambda x: (x["count"], -x["year"]))
        out["delta"] = last["count"] - first["count"]
    return out


def item_count(ins: dict) -> int:
    if not isinstance(ins, dict):
        return 0
    if ins.get("n_items"):
        try:
            return int(ins["n_items"])
        except (TypeError, ValueError):
            pass
    school = ins.get("school") or {}
    if school.get("total"):
        try:
            return int(school["total"])
        except (TypeError, ValueError):
            pass
    return 0


def _top_share(items, count_key: str = "count") -> tuple[dict | None, float, int]:
    rows = [x for x in (items or []) if isinstance(x, dict)]
    if not rows:
        return None, 0.0, 0
    total = sum(int(x.get(count_key) or 0) for x in rows)
    top = rows[0]
    share = (int(top.get(count_key) or 0) / total) if total else 1.0
    return top, share, total


def detect_low_info(ins: dict) -> dict[str, str]:
    """标出没有对比信息的维度。地域用 90% 阈值，其它维度只在单一取值时标记。"""
    flags: dict[str, str] = {}
    regions = ((ins.get("region") or {}).get("regions") or [])
    if regions:
        top, share, _ = _top_share(regions)
        name = (top or {}).get("region") or "同一地区"
        if len(regions) < 2 or share >= 0.90:
            flags["region"] = f"{name}占已识别地域的 {share * 100:.1f}%，地域几乎无差异"
    research = ((ins.get("research_regions") or {}).get("regions") or [])
    if research:
        top, share, _ = _top_share(research)
        name = (top or {}).get("region") or "同一空间"
        if len(research) < 2 or share >= 0.90:
            flags["research_regions"] = f"{name}占研究对象地域的 {share * 100:.1f}%，没有对比信息"
    types = ins.get("by_type") or []
    if types and len(types) < 2:
        flags["by_type"] = f"全部为{types[0].get('type') or '同一类别'}，类别没有对比信息"
    discs = ins.get("disc_keywords") or []
    if discs and len(discs) < 2:
        flags["disc_keywords"] = f"全部为{discs[0].get('discipline') or '同一学科'}，学科没有对比信息"
    school = ins.get("school") or {}
    distinct = int(school.get("distinct") or 0)
    top = school.get("top") or []
    if distinct == 1 or (len(top) == 1 and distinct <= 1):
        flags["school_chart"] = "仅 1 个单位，排名图没有对比信息"
    return flags


def _attention(ins: dict) -> dict:
    n = item_count(ins)
    specimen = ins.get("specimen") if isinstance(ins.get("specimen"), dict) else {}
    if n <= 2 and (specimen.get("title") or specimen.get("unit")):
        bits = [f"本名单仅 {n} 项"]
        if specimen.get("unit"):
            bits.append(f"承担单位是{specimen['unit']}")
        if specimen.get("person"):
            bits.append(f"负责人{specimen['person']}")
        text = "，".join(bits)
        if specimen.get("type"):
            text += f"，类别为{specimen['type']}"
        if specimen.get("title"):
            text += f"《{specimen['title']}》"
        if specimen.get("discipline"):
            text += f"（{specimen['discipline']}）"
        text += "。样本很小，能够核对的就是这一条（或这两条）记录本身。"
        return {"summary": f"本名单仅 {n} 项", "text": text, "evidence": "名单原始行"}

    bits: list[str] = []
    school = ins.get("school") or {}
    top = school.get("top") or []
    total = int(school.get("total") or 0)
    if top:
        first = top[0]
        why = f"{first.get('name')} 立项最多（{first.get('count')} 项"
        if total:
            why += f"，占 {int(first.get('count') or 0) / total * 100:.1f}%"
        why += "）"
        if len(top) >= 2:
            second = top[1]
            gap = int(first.get("count") or 0) - int(second.get("count") or 0)
            if gap <= 0:
                why += f"，与{second.get('name')}（{second.get('count')} 项）并列或接近"
            else:
                why += f"，比第二位{second.get('name')}（{second.get('count')} 项）多 {gap} 项"
        why += "。"
        if len(top) >= 3:
            others = "、".join(f"{x.get('name')} {x.get('count')} 项" for x in top[1:3])
            why += f"其次是{others}。"
        bits.append(why)

    examples = [e for e in (ins.get("examples") or []) if isinstance(e, dict) and e.get("title")]
    if examples:
        parts = []
        for item in examples[:3]:
            chunk = f"《{item['title']}》"
            if item.get("unit"):
                chunk = f"{item['unit']}{chunk}"
            if item.get("theme"):
                chunk += f"（{item['theme']}）"
            parts.append(chunk)
        bits.append("值得看的课题包括：" + "；".join(parts) + "。")

    for fact in (ins.get("focus_facts") or [])[:2]:
        if not isinstance(fact, dict) or not fact.get("term"):
            continue
        line = f"与「{fact.get('term')}」相关的有 {fact.get('total', 0)} 项"
        schools = fact.get("schools") or []
        if schools:
            lead = "、".join(f"{s.get('name')} {s.get('count')} 项" for s in schools[:3])
            line += f"，较多的单位是{lead}"
        bits.append(line + "。")

    text = "".join(bits) or "数据不足以判断哪些单位或课题更值得关注。"
    summary = text.split("。")[0]
    return {"summary": summary, "text": text, "evidence": "按立项数与题名统计，不引入外部判断"}


def _change(ins: dict) -> dict:
    profile = ins.get("year") if isinstance(ins.get("year"), dict) else {}
    years = profile.get("years") or []
    if profile.get("has_comparison") and len(years) >= 2:
        first = profile.get("first") or years[0]
        last = profile.get("last") or years[-1]
        delta = int(profile.get("delta", last["count"] - first["count"]))
        if delta > 0:
            direction = "增加"
        elif delta < 0:
            direction = "减少"
        else:
            direction = "持平"
        text = (
            f"{first['year']} 年 {first['count']} 项，{last['year']} 年 {last['count']} 项，"
            f"首尾对比{direction} {abs(delta)} 项"
        )
        if first["count"]:
            text += f"（{delta / first['count'] * 100:+.1f}%）"
        peak = profile.get("peak") or {}
        if peak.get("year") and peak["year"] not in {first["year"], last["year"]}:
            text += f"；最高为 {peak['year']} 年 {peak['count']} 项"
        text += "。"
        return {
            "has_comparison": True,
            "summary": f"{first['year']} 年至 {last['year']} 年{direction} {abs(delta)} 项",
            "text": text,
            "evidence": f"按「{profile.get('source_col') or '年份'}」列计数",
        }
    if len(years) == 1:
        text = (
            f"本名单记录的年份均为 {years[0]['year']} 年（{years[0]['count']} 项），"
            "没有可对比的往年或往期数据，无法判断同比变化。"
        )
    else:
        text = "本名单没有可对比的多个年份字段，无法判断同比或与往期的变化。"
    return {
        "has_comparison": False,
        "summary": "无法判断同比变化",
        "text": text,
        "evidence": "名单中缺少可对比的年份序列",
    }


def _gaps(ins: dict) -> dict:
    n = item_count(ins)
    if n <= 2:
        text = f"仅 {n} 项，样本过小，无法判断哪些研究领域明显空白。"
        return {"summary": "样本过小，无法判断空白领域", "text": text, "items": [], "evidence": "样本量"}

    items: list[dict] = []
    types = [x for x in (ins.get("by_type") or []) if isinstance(x, dict)]
    present: set[str] = set()
    for row in types:
        label = str(row.get("type") or "")
        for key, _canon in _SS_TYPES:
            if key in label:
                present.add(key)
    if len(present) >= 2:
        missing = [canon for key, canon in _SS_TYPES if key not in present]
        seen = "、".join(canon for key, canon in _SS_TYPES if key in present)
        if missing:
            items.append({
                "kind": "type",
                "text": f"本名单已出现{seen}，未见" + "、".join(missing) + "。",
            })

    discs = [x for x in (ins.get("disc_keywords") or []) if isinstance(x, dict)]
    if len(discs) >= 4:
        lead = discs[0]
        thin = [d for d in discs[1:] if int(d.get("count") or 0) <= max(1, int(lead.get("count") or 0) // 5)]
        thin = thin[-3:]
        if thin:
            items.append({
                "kind": "discipline",
                "text": (
                    "学科上相对偏少的是"
                    + "、".join(f"{d.get('discipline')}（{d.get('count')} 项）" for d in thin)
                    + f"，而{lead.get('discipline')}有 {lead.get('count')} 项。"
                ),
            })

    policy = ins.get("policy_gap") if isinstance(ins.get("policy_gap"), dict) else {}
    raw_gaps = [g for g in (policy.get("gaps") or []) if isinstance(g, dict)]
    if not raw_gaps:
        raw_gaps = [
            g for g in (policy.get("directions") or [])
            if isinstance(g, dict) and g.get("level") in {"空白", "薄弱"}
        ]
    if n >= 10 and raw_gaps:
        pick = raw_gaps[:3]
        parts = [
            f"「{g.get('name')}」{g.get('level')}（题名命中 {g.get('count')} 项）"
            for g in pick if g.get("name")
        ]
        if parts:
            items.append({
                "kind": "policy",
                "text": "对照公开政策概念，题名中" + "；".join(parts) + "。这是检索计数，不是申报建议。",
            })

    if not items:
        text = "按当前名单的类别、学科和题名对照，没有足够依据指出明显空白领域。"
        return {"summary": "没有足够依据指出明显空白", "text": text, "items": [], "evidence": "类别/学科/题名对照"}
    text = "".join(item["text"] for item in items)
    return {
        "summary": items[0]["text"].rstrip("。"),
        "text": text,
        "items": items,
        "evidence": "未见的项目类别、偏少的学科，以及政策概念在题名中的命中数",
    }


def build_business_findings(ins: dict) -> dict:
    return {
        "attention": _attention(ins),
        "change": _change(ins),
        "gaps": _gaps(ins),
    }


def _business_conclusions(findings: dict) -> list[dict]:
    out = []
    mapping = (
        ("关注对象", "attention"),
        ("变化", "change"),
        ("空白领域", "gaps"),
    )
    for title, key in mapping:
        block = findings.get(key) or {}
        text = str(block.get("text") or "").strip()
        if not text:
            continue
        out.append({
            "title": title,
            "text": text,
            "evidence": block.get("evidence") or "由名单计数直接支持",
        })
    return out


def _prefer_gaps(old: dict | None, new: dict | None) -> dict:
    old = old or {}
    new = new or {}
    if len(old.get("items") or []) > len(new.get("items") or []):
        return old
    return new or old


def apply_business_spine(roster: dict) -> dict:
    """补充业务发现、去掉无信息量维度，保留仍有意义的原有结构结论。"""
    if not isinstance(roster, dict) or not roster:
        return roster
    out = dict(roster)
    count = item_count(out)
    if count:
        out["n_items"] = count
    out["short_roster"] = count <= 2 if count else bool(out.get("short_roster"))
    prev_low = dict(out.get("low_info_axes") or {})
    low = {**prev_low, **detect_low_info(out)}
    out["low_info_axes"] = low

    old_findings = out.get("business_findings") if isinstance(out.get("business_findings"), dict) else {}
    findings = build_business_findings(out)
    if old_findings.get("gaps"):
        findings["gaps"] = _prefer_gaps(old_findings.get("gaps"), findings.get("gaps"))
    out["business_findings"] = findings

    existing = [c for c in (out.get("conclusions") or []) if isinstance(c, dict)]
    drop_titles = set(_BIZ_TITLES)
    for axis, titles in _DROP_TITLES.items():
        if axis in low:
            drop_titles.update(titles)
    kept = [c for c in existing if c.get("title") not in drop_titles]
    focus = [c for c in kept if c.get("title") == "读者关注"]
    rest = [c for c in kept if c.get("title") != "读者关注"]
    out["conclusions"] = focus + _business_conclusions(findings) + rest

    for axis in list(low):
        if axis == "school_chart":
            continue
        for key in _HIDE_KEYS.get(axis, (axis,)):
            out.pop(key, None)

    if out.get("section_order"):
        blocked = {k for k in low if k != "school_chart"}
        out["section_order"] = [k for k in out["section_order"] if k not in blocked]
        out["section_rank"] = {key: i + 2 for i, key in enumerate(out["section_order"])}
    return out


def _is_region_chart(item: dict) -> bool:
    title = str(item.get("title") or "")
    dim = str(item.get("dim") or "")
    return (
        "地域" in title or "省份" in title
        or dim in {"地域", "省份", "地区", "省"}
        or "研究关注" in title or "研究对象" in title
    )


def _is_school_chart(item: dict) -> bool:
    title = str(item.get("title") or "")
    dim = str(item.get("dim") or "")
    return dim in {"单位", "学校", "高校", "院校"} or "学校" in title or "单位排名" in title or "高校分布" in title


def _chart_values(item: dict) -> list[float]:
    chart = item.get("chart") if isinstance(item.get("chart"), dict) else {}
    series = chart.get("series") or []
    data = []
    if series and isinstance(series[0], dict):
        data = series[0].get("data") or []
    out = []
    for val in data:
        try:
            out.append(float(val))
        except (TypeError, ValueError):
            continue
    return out


def filter_charts_for_business(chart_plan: dict | None, roster: dict | None) -> dict:
    """去掉短名单假图、退化地域图和单一取值的构成图；其余业务图保留。"""
    if not isinstance(chart_plan, dict):
        return {"findings": [], "count": 0}
    roster = roster or {}
    findings = [f for f in (chart_plan.get("findings") or []) if isinstance(f, dict)]
    if roster.get("short_roster"):
        chart_plan["findings"] = []
        chart_plan["count"] = 0
        return chart_plan
    low = roster.get("low_info_axes") or {}
    kept = []
    for item in findings:
        title = str(item.get("title") or "")
        dim = str(item.get("dim") or "")
        chart = item.get("chart") if isinstance(item.get("chart"), dict) else {}
        cats = list(chart.get("categories") or [])
        values = _chart_values(item)
        if "region" in low and _is_region_chart(item):
            continue
        if "research_regions" in low and ("研究关注" in title or "研究对象" in title):
            continue
        if "by_type" in low and (dim in {"项目类别", "类别"} or "类别构成" in title):
            continue
        if "disc_keywords" in low and (dim == "学科" or "学科" in title):
            continue
        if "school_chart" in low and _is_school_chart(item):
            continue
        if values and _is_region_chart(item):
            total = sum(values)
            if total and max(values) / total >= 0.90:
                continue
        ctype = str(chart.get("type") or "")
        if 0 < len(cats) < 2 and ctype in {"donut", "pie", "bar-v", "bar-h", "line"}:
            continue
        kept.append(item)
    chart_plan["findings"] = kept
    chart_plan["count"] = len(kept)
    return chart_plan
