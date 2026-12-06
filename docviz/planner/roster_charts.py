"""名单报告的图表补全：保证饼图 / 纵向柱 / 折线 / 词云等业务图能出现。"""
from __future__ import annotations

import re

_YEARISH = re.compile(r"^(?:19|20)\d{2}(?:年|年度)?$")


def _finding_chart_type(item) -> str:
    chart = item.get("chart") if isinstance(item, dict) else getattr(item, "chart", None)
    if isinstance(chart, dict):
        return str(chart.get("type") or "")
    return ""


def _as_finding_dict(item) -> dict:
    if isinstance(item, dict):
        return item
    return {
        "kind": item.kind, "title": item.title, "claim": item.claim, "dim": item.dim,
        "salience": item.salience, "strength": item.strength, "derived": item.derived,
        "chart": item.chart, "table": item.table, "basis": item.basis,
        "count_based": item.count_based, "src": getattr(item, "src", ""),
    }


def _pack_chart(kind: str, title: str, dim: str, claim: str, chart: dict,
                table: dict, basis: str) -> dict:
    return {
        "kind": kind, "title": title, "claim": claim, "dim": dim,
        "salience": 0.72, "strength": "中", "derived": False,
        "chart": chart, "table": table, "basis": basis,
        "count_based": True, "src": "table",
    }


def _hot_words(roster: dict | None) -> list[tuple[str, int]]:
    top = ((roster or {}).get("hot") or {}).get("top") or []
    out: list[tuple[str, int]] = []
    seen: set[str] = set()
    for item in top:
        if not isinstance(item, dict):
            continue
        word = str(item.get("word") or item.get("name") or "").strip()
        if not word or word in seen:
            continue
        try:
            count = int(item.get("count") or item.get("value") or 0)
        except (TypeError, ValueError):
            count = 0
        if count <= 0:
            count = 1
        seen.add(word)
        out.append((word, count))
    return out


def make_wordcloud_finding(roster: dict | None) -> dict | None:
    """有至少两个热点词时才生成词云图，否则返回 None（调用方应记入缺失）。"""
    words = _hot_words(roster)
    if len(words) < 2:
        return None
    cats = [w for w, _ in words]
    data = [c for _, c in words]
    lead = "、".join(cats[:3])
    return _pack_chart(
        "keywords", "题名研究热点词云", "题名热点",
        f"题名热点集中在{lead}（共 {len(cats)} 个词）。",
        {
            "type": "wordcloud", "unit": "次",
            "categories": cats,
            "series": [{"name": "词频", "data": data}],
            "words": [{"name": w, "value": c} for w, c in words],
        },
        {"cols": ["词语", "次数"], "rows": [[w, c] for w, c in words]},
        "口径：从课题名称提取热点词，按词频绘制词云",
    )


def apply_wanted_chart_types(findings: list, wanted: list | None,
                             roster: dict | None = None) -> tuple[list, list[str]]:
    """把用户点名的图类型落到已有结论上，并返回仍无法生成的类型。"""
    items = [_as_finding_dict(f) for f in (findings or [])]
    wanted_list = [str(w) for w in (wanted or []) if w]
    roster = roster or {}

    for f in items:
        chart = f.get("chart") if isinstance(f.get("chart"), dict) else None
        if not chart:
            continue
        cats = chart.get("categories") or []
        maxlen = max((len(str(c)) for c in cats), default=0)
        if "bar-v" in wanted_list and chart.get("type") == "bar-h" and len(cats) <= 16:
            chart["type"] = "bar-v"
        if "bar-h" in wanted_list and chart.get("type") == "bar-v":
            chart["type"] = "bar-h"
        if "donut" in wanted_list and f.get("kind") == "composition":
            chart["type"] = "donut"
        if "line" in wanted_list and (
            f.get("kind") == "trend"
            or (cats and maxlen <= 6 and all(_YEARISH.match(str(c)) for c in cats))
        ):
            chart["type"] = "line"
            f["kind"] = "trend"

    have = {_finding_chart_type(f) for f in items}
    if "bar-v" not in have:
        candidates = [
            f for f in items
            if _finding_chart_type(f) == "bar-h"
            and len((f.get("chart") or {}).get("categories") or []) <= 16
        ]
        if candidates:
            pick = min(
                candidates,
                key=lambda f: (
                    max((len(str(c)) for c in (f.get("chart") or {}).get("categories") or []), default=99),
                    len((f.get("chart") or {}).get("categories") or []),
                ),
            )
            pick["chart"]["type"] = "bar-v"
            have.add("bar-v")

    if "line" in wanted_list and "line" not in have:
        for f in items:
            cats = ((f.get("chart") or {}).get("categories") or [])
            if cats and all(_YEARISH.match(str(c)) for c in cats):
                f["chart"]["type"] = "line"
                f["kind"] = "trend"
                have.add("line")
                break

    if "wordcloud" not in have:
        extra = make_wordcloud_finding(roster)
        if extra:
            # 用户点名要词云，或后续 enrich 已决定需要词云时才插入。
            if "wordcloud" in wanted_list:
                items.append(extra)
                have.add("wordcloud")

    present = {
        "heatmap": "heatmap" in have,
        "donut": "donut" in have,
        "line": "line" in have,
        "bar-v": "bar-v" in have,
        "bar-h": "bar-h" in have,
        "bar": "bar-h" in have or "bar-v" in have,
        "wordcloud": "wordcloud" in have,
    }
    missing = [w for w in wanted_list if not present.get(w)]
    return items, missing


def enrich_roster_chart_plan(chart_plan: dict, roster: dict | None,
                             wanted: list | None = None) -> dict:
    """名单报告补上饼图 / 纵向柱 / 词云等业务图，避免只剩横向条。"""
    if not isinstance(chart_plan, dict):
        return {"findings": [], "count": 0, "roster_mode": True}
    findings = [_as_finding_dict(f) for f in (chart_plan.get("findings") or [])]
    roster = roster or {}
    have_types = {_finding_chart_type(f) for f in findings}
    titles = {str(f.get("title") or "") for f in findings}

    def add(item: dict) -> None:
        if item["title"] in titles:
            return
        if any(f.get("dim") == item["dim"] and f.get("kind") == item["kind"] for f in findings):
            return
        if item["chart"]["type"] == "donut" and "donut" in have_types:
            return
        if item["chart"]["type"] == "wordcloud" and "wordcloud" in have_types:
            return
        findings.append(item)
        have_types.add(item["chart"]["type"])
        titles.add(item["title"])

    type_counts: dict[str, int] = {}
    school = roster.get("school") or {}
    for row in (school.get("all") or school.get("top") or []):
        for bt in row.get("by_type") or []:
            label = str(bt.get("label") or "").strip()
            if label:
                type_counts[label] = type_counts.get(label, 0) + int(bt.get("count") or 0)
    if not type_counts:
        for row in roster.get("by_type") or []:
            label = str(row.get("type") or "").strip()
            if label:
                type_counts[label] = int(row.get("count") or 0)
    if len(type_counts) >= 2 and "donut" not in have_types:
        items = sorted(type_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        cats = [k for k, _ in items]
        data = [v for _, v in items]
        total = sum(data) or 1
        add(_pack_chart(
            "composition", "项目类别构成", "项目类别",
            f"类别构成：{cats[0]} 占 {data[0] / total * 100:.1f}%（{data[0]} 项）。",
            {"type": "donut", "unit": "项", "categories": cats,
             "series": [{"name": "立项数", "data": data}]},
            {"cols": ["类别", "数量", "占比%"],
             "rows": [[k, v, round(v / total * 100, 1)] for k, v in items]},
            "口径：按项目类别计数",
        ))

    regions = (roster.get("region") or {}).get("regions") or []
    region_total = sum(int(r.get("count") or 0) for r in regions)
    region_share = (int(regions[0].get("count") or 0) / region_total) if regions and region_total else 1
    if (
        len(regions) >= 2 and region_share < 0.90
        and "region" not in (roster.get("low_info_axes") or {})
        and not any(
            "地域" in (f.get("title") or "") or f.get("dim") in {"地域", "省份"} for f in findings
        )
    ):
        cats = [str(r.get("name") or r.get("region") or "").strip() for r in regions]
        data = [int(r.get("count") or 0) for r in regions]
        paired = [(c, v) for c, v in zip(cats, data) if c][:20]
        if len(paired) >= 2:
            cats = [c for c, _ in paired]
            data = [v for _, v in paired]
            ctype = "bar-v" if len(cats) <= 16 else "bar-h"
            add(_pack_chart(
                "ranking", "地域分布", "地域",
                f"地域分布：首位 {cats[0]} {data[0]} 项。",
                {"type": ctype, "unit": "项", "categories": cats,
                 "series": [{"name": "立项数", "data": data}]},
                {"cols": ["地域", "数量"], "rows": [[c, v] for c, v in paired]},
                "口径：按单位所在省份计数",
            ))

    years = ((roster.get("year") or {}).get("years") or [])
    if len(years) >= 2 and not roster.get("short_roster"):
        cats = [str(y.get("year")) for y in years]
        data = [int(y.get("count") or 0) for y in years]
        add(_pack_chart(
            "trend", "立项数量变化", "年份",
            f"{cats[0]} 年 {data[0]} 项，{cats[-1]} 年 {data[-1]} 项。",
            {"type": "line", "unit": "项", "categories": cats,
             "series": [{"name": "立项数", "data": data}]},
            {"cols": ["年份", "数量"], "rows": [[c, v] for c, v in zip(cats, data)]},
            "口径：按年份列计数",
        ))

    extra = make_wordcloud_finding(roster)
    if extra and not roster.get("short_roster"):
        add(extra)

    findings, missing = apply_wanted_chart_types(findings, wanted, roster)
    chart_plan["findings"] = findings
    chart_plan["count"] = len(findings)
    chart_plan["roster_mode"] = True
    chart_plan["wanted_charts_missing"] = missing
    return chart_plan
