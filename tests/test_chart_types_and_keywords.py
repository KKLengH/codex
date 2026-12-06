# -*- coding: utf-8 -*-
"""今日五项：图表类型、需求识别、名单业务模块、关键词禁词。不联网。"""
from __future__ import annotations

from docviz.analyzers.keywords import keywords_and_cloud
from docviz.analyzers.roster_insight import _blocked_hot, build_roster_insights
from docviz.config import Config
from docviz.models import DocumentModel, Paragraph, TableBlock
from docviz.nlp.schema_terms import is_empty_keyword
from docviz.pipeline import analyze
from docviz.planner.findings import _bar_orientation, build_findings
from docviz.planner.roster_charts import apply_wanted_chart_types, enrich_roster_chart_plan
from docviz.planner.records import RecordSet, _profile
from docviz.report.briefs import apply_brief
from docviz.report.options import default_options


def _rs(columns, rows, name="名单"):
    rs = RecordSet(name=name, source="table", columns=columns, rows=rows)
    _profile(rs)
    return rs


def _medium_roster(n=36):
    schools = ["山东大学", "北京大学", "复旦大学", "中国人民大学",
               "武汉大学", "吉林大学", "南开大学", "厦门大学"]
    types = ["一般项目", "重点项目", "青年项目"]
    discs = ["管理学", "经济学", "教育学", "法学", "社会学"]
    years = ["2022", "2023", "2024"]
    rows = []
    for i in range(n):
        rows.append({
            "序号": str(i + 1),
            "项目名称": "数字经济与乡村振兴协同治理研究%d" % i,
            "学校名称": schools[i % len(schools)],
            "项目类别": types[i % len(types)],
            "所在学科": discs[i % len(discs)],
            "立项年份": years[i % len(years)],
        })
    return _rs(
        ["序号", "项目名称", "学校名称", "项目类别", "所在学科", "立项年份"],
        rows,
    )


def test_schema_words_are_not_keywords():
    assert is_empty_keyword("项目")
    assert is_empty_keyword("名称")
    assert is_empty_keyword("类别")
    assert is_empty_keyword("一般项目")
    assert is_empty_keyword("青年项目")
    assert is_empty_keyword("项目名称")
    assert _blocked_hot("项目")
    assert not is_empty_keyword("数字经济")
    assert not is_empty_keyword("乡村振兴")
    text = "项目名称 项目类别 项目 项目 项目 数字经济 数字经济 乡村振兴 乡村振兴 协同治理"
    model = DocumentModel(paragraphs=[Paragraph(text=text)] * 8, title="名单")
    out = keywords_and_cloud(model, Config())
    words = [x["word"] for x in out.get("top") or []]
    cloud = [x["name"] for x in out.get("cloud") or []]
    assert "项目" not in words
    assert "名称" not in words
    assert "类别" not in words
    assert "项目名称" not in words
    assert "项目" not in cloud
    assert "名称" not in cloud
    assert any(w in words or w in cloud for w in (
        "数字经济", "乡村振兴", "协同治理", "数字", "经济", "乡村", "振兴", "协同", "治理",
    ))


def test_brief_recognizes_chart_verbs():
    opts = apply_brief(default_options(), "请画饼图、折线图、词云和纵向柱状图")
    wanted = opts.get("wanted_charts") or []
    assert "donut" in wanted
    assert "line" in wanted
    assert "wordcloud" in wanted
    assert "bar-v" in wanted
    assert "图：饼/环形图" in (opts.get("brief_applied") or [])
    assert "图：折线图" in (opts.get("brief_applied") or [])
    assert "图：词云" in (opts.get("brief_applied") or [])
    assert "图：纵向柱状图" in (opts.get("brief_applied") or [])
    assert opts.get("brief_unapplied") == []


def test_ranking_orientation_short_vs_long():
    assert _bar_orientation(["一般", "重点", "青年", "西部"]) == "bar-v"
    assert _bar_orientation(["北京大学人文社会科学研究院", "山东大学哲学与社会发展学院"] * 6) == "bar-h"


def test_roster_findings_include_multiple_chart_types():
    rs = _medium_roster()
    assert rs.types.get("立项年份") == "time"
    findings = build_findings(None, [rs], {}, max_items=10)
    types = [(f.chart or {}).get("type") for f in findings]
    kinds = [f.kind for f in findings]
    assert findings, "名单应当产出结论图"
    assert "composition" in kinds or "donut" in types
    assert any(t in types for t in ("bar-h", "bar-v"))
    assert "line" in types or "trend" in kinds
    assert "heatmap" in types or "cross" in kinds


def test_enrich_adds_pie_and_vertical_bar():
    rs = _medium_roster()
    roster = build_roster_insights(None, [rs], cfg=Config())
    assert roster.get("active")
    plan = {"findings": [], "count": 0}
    enrich_roster_chart_plan(plan, roster, ["donut", "bar-v", "wordcloud"])
    types = [(f.get("chart") or {}).get("type") for f in plan["findings"]]
    assert "donut" in types
    assert "bar-v" in types
    missing = plan.get("wanted_charts_missing") or []
    assert "donut" not in missing
    if (roster.get("hot") or {}).get("top"):
        assert "wordcloud" in types
        assert "wordcloud" not in missing
    else:
        assert "wordcloud" in missing


def test_wanted_converts_short_bar_to_vertical():
    findings = [{
        "kind": "ranking", "title": "类别分布", "claim": "x", "dim": "项目类别",
        "salience": 0.8, "strength": "中", "derived": False,
        "chart": {"type": "bar-h", "categories": ["一般项目", "重点项目", "青年项目"],
                  "series": [{"name": "数量", "data": [12, 8, 6]}]},
        "table": {}, "basis": "", "count_based": True, "src": "table",
    }]
    out, missing = apply_wanted_chart_types(findings, ["bar-v"], roster={})
    assert out[0]["chart"]["type"] == "bar-v"
    assert "bar-v" not in missing


def test_analyze_roster_business_only_and_charts():
    header = ["序号", "项目名称", "学校名称", "项目类别", "所在学科", "立项年份"]
    body = []
    schools = ["山东大学", "北京大学", "复旦大学", "武汉大学"]
    types = ["一般项目", "重点项目", "青年项目"]
    discs = ["管理学", "经济学", "教育学", "法学"]
    years = ["2022", "2023", "2024"]
    for i in range(24):
        body.append([
            str(i + 1),
            "数字经济与乡村振兴研究%d" % i,
            schools[i % len(schools)],
            types[i % len(types)],
            discs[i % len(discs)],
            years[i % len(years)],
        ])
    model = DocumentModel(
        source_name="demo-roster.pdf",
        file_type="pdf",
        title="社科立项名单",
        paragraphs=[Paragraph(text="社科立项名单")],
        tables=[TableBlock(rows=[header] + body, page=1)],
        meta={"pages": 1, "tables": 1},
    )
    cfg = Config()
    cfg.llm.enabled = False
    cfg.llm.extract_resolve = False
    cfg.llm.subject_resolve = False
    cfg.llm.table_resolve = False
    cfg.llm.profile_resolve = False
    cfg.llm.api_key = ""
    cfg.llm.base_url = ""
    cfg.llm.model = ""
    brief = apply_brief(default_options(), "请画饼图、纵向柱状图、折线图和词云")
    result = analyze(model, cfg, report_options=brief)
    overview = (result.get("insights") or {}).get("overview") or ""
    assert "阅读" not in overview
    assert "分钟" not in overview
    assert "字数" not in overview
    assert result.get("keywords") == {}
    assert result.get("readability") == {}
    assert result.get("sentiment") == {}
    roster = result.get("roster") or {}
    assert roster.get("active")
    hot = [x["word"] for x in (roster.get("hot") or {}).get("top") or []]
    assert "项目" not in hot
    assert all("项目" not in w for w in hot)
    assert "经济乡村" not in hot
    assert "乡村协同" not in hot
    assert any(w == "数字经济" or "数字经济" in w for w in hot)
    findings = ((result.get("chart_plan") or {}).get("findings")) or []
    ctypes = [(f.get("chart") or {}).get("type") for f in findings]
    assert "donut" in ctypes
    assert any(t in ctypes for t in ("bar-v", "bar-h", "line", "heatmap"))
    assert (result.get("report_options") or {}).get("show_perspectives") is True
    applied = (result.get("report_options") or {}).get("brief_applied") or []
    assert any(("饼" in x) or ("环形" in x) for x in applied)
    assert any(("纵向" in x) or ("柱状" in x) for x in applied)

def test_phrases_do_not_bridge_across_particles():
    from docviz.analyzers.roster_insight import _phrases
    got = _phrases("数字经济与乡村振兴协同治理研究")
    assert "经济乡村" not in got
    assert "乡村协同" not in got
    assert "数字经济" in got
    assert "乡村振兴" in got
    assert "协同治理" in got

