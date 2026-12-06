# -*- coding: utf-8 -*-
"""业务发现是增量补充：去掉无信息量维度，保留有意义的结构。"""
from docviz.analyzers.llm_narrative import _pack
from docviz.analyzers.roster_business import (
    apply_business_spine,
    detect_low_info,
    filter_charts_for_business,
    year_profile,
)
from docviz.analyzers.roster_insight import build_roster_insights, conclusions
from docviz.config import Config
from docviz.planner.records import RecordSet, _profile
from docviz.planner.roster_charts import enrich_roster_chart_plan
from docviz.report.roster_templates import emphasize_roster, roster_overview, scene_by_id


def _rs(columns, rows, name="名单"):
    rs = RecordSet(name=name, source="table", columns=columns, rows=rows)
    _profile(rs)
    return rs


def _xinjiang_rows(n=12):
    schools = ["新疆大学", "石河子大学", "新疆师范大学", "伊犁师范大学"]
    types = ["一般项目", "青年项目", "重点项目"]
    discs = ["民族学", "教育学", "应用经济", "中国文学"]
    rows = []
    for i in range(n):
        rows.append({
            "项目名称": ("铸牢中华民族共同体意识研究%d" % i) if i < 4 else ("乡村振兴与县域治理研究%d" % i),
            "学校名称": schools[i % len(schools)],
            "项目类别": types[i % len(types)],
            "所在学科": discs[i % len(discs)],
        })
    return _rs(["项目名称", "学校名称", "项目类别", "所在学科"], rows)


def test_degenerate_region_dropped_but_structure_kept():
    roster = build_roster_insights(None, [_xinjiang_rows(12)], cfg=Config())
    assert roster.get("active")
    assert "region" in (roster.get("low_info_axes") or {})
    assert not (roster.get("region") or {}).get("regions")
    titles = [c.get("title") for c in (roster.get("conclusions") or [])]
    assert "关注对象" in titles
    assert "变化" in titles
    assert "空白领域" in titles
    assert "地域格局" not in titles
    assert "单位格局" in titles
    assert (roster.get("school") or {}).get("total") == 12
    overview = roster_overview(roster)
    assert "新疆大学" in overview or "立项" in overview
    packed, _ = _pack(roster)
    assert "信息量不足的维度" in packed
    assert "省份分布前 3" not in packed


def test_mixed_provinces_keep_region():
    rows = []
    for i, school in enumerate(["山东大学", "北京大学", "复旦大学", "武汉大学", "南京大学", "浙江大学"]):
        rows.append({
            "项目名称": "数字经济与治理研究%d" % i,
            "学校名称": school,
            "项目类别": "一般项目" if i % 2 == 0 else "青年项目",
            "所在学科": "管理学" if i < 3 else "经济学",
        })
    roster = build_roster_insights(None, [_rs(["项目名称", "学校名称", "项目类别", "所在学科"], rows)], cfg=Config())
    titles = [c.get("title") for c in (roster.get("conclusions") or [])]
    assert "地域格局" in titles
    assert "关注对象" in titles
    assert (roster.get("region") or {}).get("regions")


def test_short_roster_oneliner_no_charts():
    rs = _rs(
        ["项目名称", "项目类别", "学校名称", "学科门类"],
        [{
            "项目名称": "固边兴边战略下西藏边境国门学校布局优化研究",
            "项目类别": "青年基金项目",
            "学校名称": "西藏民族大学",
            "学科门类": "教育学",
        }],
    )
    roster = build_roster_insights(None, [rs], cfg=Config())
    assert roster.get("short_roster")
    overview = roster_overview(roster)
    assert "西藏民族大学" in overview
    assert "固边兴边" in overview
    assert "仅 1 项" in overview
    texts = " ".join(c.get("text") or "" for c in (roster.get("conclusions") or []))
    assert "无法判断同比" in texts or "无法判断同比变化" in texts
    assert "样本过小" in texts
    plan = enrich_roster_chart_plan({"findings": [
        {"title": "地域分布", "dim": "地域", "chart": {"type": "bar-v", "categories": ["西藏"], "series": [{"data": [1]}]}}
    ], "count": 1}, roster, ["donut", "wordcloud", "line"])
    plan = filter_charts_for_business(plan, roster)
    assert plan["findings"] == []
    assert plan["count"] == 0


def test_year_change_when_present():
    rows = []
    for i in range(10):
        rows.append({
            "项目名称": "数字乡村治理研究%d" % i,
            "学校名称": "浙江大学" if i < 6 else "宁波大学",
            "项目类别": "一般项目" if i % 2 == 0 else "青年项目",
            "所在学科": "社会学",
            "立项年份": "2024" if i < 4 else "2025",
        })
    rs = _rs(["项目名称", "学校名称", "项目类别", "所在学科", "立项年份"], rows)
    prof = year_profile(rs, "立项年份")
    assert prof.get("has_comparison")
    assert prof["first"]["year"] == 2024 and prof["first"]["count"] == 4
    assert prof["last"]["year"] == 2025 and prof["last"]["count"] == 6
    roster = build_roster_insights(None, [rs], cfg=Config())
    change = (roster.get("business_findings") or {}).get("change") or {}
    assert change.get("has_comparison")
    assert "2024 年 4 项" in change.get("text", "")
    assert "2025 年 6 项" in change.get("text", "")
    overview = roster_overview(roster)
    assert "2024" in overview and "2025" in overview


def test_missing_type_is_a_grounded_gap():
    rows = []
    for i in range(10):
        rows.append({
            "项目名称": "共同富裕与基层治理研究%d" % i,
            "学校名称": "浙江大学" if i < 5 else "浙江师范大学",
            "项目类别": "一般项目" if i < 6 else "青年项目",
            "所在学科": "应用经济" if i < 4 else "社会学",
        })
    roster = build_roster_insights(None, [_rs(["项目名称", "学校名称", "项目类别", "所在学科"], rows)], cfg=Config())
    gaps = ((roster.get("business_findings") or {}).get("gaps") or {}).get("text") or ""
    assert "一般项目" in gaps and "青年项目" in gaps
    assert "重点项目" in gaps or "重大项目" in gaps


def test_filter_drops_90_percent_region_chart():
    plan = {"findings": [
        {"title": "地域分布", "dim": "地域", "chart": {"type": "bar-v", "categories": ["新疆", "北京"], "series": [{"data": [29, 1]}]}},
        {"title": "高校分布", "dim": "学校", "chart": {"type": "bar-v", "categories": ["新疆大学", "石河子大学"], "series": [{"data": [8, 5]}]}},
    ], "count": 2}
    roster = {"low_info_axes": {"region": "新疆占 96.7%"}, "short_roster": False}
    out = filter_charts_for_business(plan, roster)
    titles = [f.get("title") for f in out["findings"]]
    assert "地域分布" not in titles
    assert "高校分布" in titles


def test_emphasis_sample_without_findings_still_uses_scene_tone():
    sample = {
        "active": True,
        "school": {"total": 32, "distinct": 2, "top": [{"name": "山东大学", "count": 16}], "unit": "项"},
        "region": {"regions": [{"region": "山东", "count": 16}, {"region": "北京", "count": 16}]},
        "hot": {"top": [{"word": "数字经济", "count": 8}]},
        "by_type": [{"type": "青年项目", "count": 16}, {"type": "重大招标项目", "count": 16}],
        "conclusions": [
            {"title": "单位格局", "text": "单位"},
            {"title": "地域格局", "text": "地域"},
            {"title": "研究热点", "text": "热点"},
        ],
    }
    youth = emphasize_roster(sample, scene_by_id("moe_plan_youth"))
    assert roster_overview(youth).startswith("高校项目结构与研究主题")
    assert detect_low_info(sample).get("region") is None


def test_apply_spine_is_additive():
    raw = {
        "active": True,
        "n_items": 20,
        "school": {"total": 20, "distinct": 5, "top": [
            {"name": "浙江大学", "count": 6},
            {"name": "宁波大学", "count": 4},
        ]},
        "region": {"regions": [{"region": "浙江", "count": 19}, {"region": "上海", "count": 1}], "coverage": 100},
        "by_type": [{"type": "一般项目", "count": 12}, {"type": "青年项目", "count": 8}],
        "hot": {"top": [{"word": "数字经济", "count": 5}]},
        "conclusions": [
            {"title": "单位格局", "text": "浙江大学最多"},
            {"title": "地域格局", "text": "浙江最多"},
            {"title": "研究热点", "text": "数字经济"},
            {"title": "类别结构", "text": "一般项目最多"},
        ],
    }
    out = apply_business_spine(raw)
    titles = [c.get("title") for c in out["conclusions"]]
    assert titles[:3] == ["关注对象", "变化", "空白领域"]
    assert "单位格局" in titles
    assert "研究热点" in titles
    assert "类别结构" in titles
    assert "地域格局" not in titles
    assert not out.get("region")
