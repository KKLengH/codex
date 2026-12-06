# -*- coding: utf-8 -*-
"""新数据重测 P1：词云假成功、1 行名单、批量不堵站、主题×单位、标题乱码。"""
from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from docviz.analyzers.roster_insight import (
    _looks_like_roster_columns,
    _reject_short_roster,
    attach_reader_focus,
    build_roster_insights,
)
from docviz.config import Config
from docviz.extractors.base import clean_document_title
from docviz.models import DocumentModel, Paragraph, TableBlock
from docviz.pipeline import analyze
from docviz.planner.records import RecordSet, _profile
from docviz.planner.roster_charts import apply_wanted_chart_types, enrich_roster_chart_plan
from docviz.report.briefs import apply_brief
from docviz.report.options import default_options
from docviz.report.roster_templates import emphasize_roster
from docviz.web.routes import create_app


def _rs(columns, rows, name="名单"):
    rs = RecordSet(name=name, source="table", columns=columns, rows=rows)
    _profile(rs)
    return rs


def test_wordcloud_is_injected_when_hot_terms_exist():
    roster = {"hot": {"top": [
        {"word": "乡村振兴", "count": 4},
        {"word": "数字经济", "count": 3},
        {"word": "文化传承", "count": 2},
    ]}}
    out, missing = apply_wanted_chart_types([], ["wordcloud", "donut"], roster)
    types = [(f.get("chart") or {}).get("type") for f in out]
    assert "wordcloud" in types
    assert "wordcloud" not in missing
    assert "donut" in missing
    cloud = next(f for f in out if (f.get("chart") or {}).get("type") == "wordcloud")
    words = (cloud.get("chart") or {}).get("words") or []
    assert {w["name"] for w in words} >= {"乡村振兴", "数字经济"}


def test_wordcloud_missing_when_no_hot_terms():
    out, missing = apply_wanted_chart_types([], ["wordcloud"], roster={"hot": {"top": []}})
    types = [(f.get("chart") or {}).get("type") for f in out]
    assert "wordcloud" not in types
    assert "wordcloud" in missing


def test_enrich_adds_real_wordcloud():
    roster = {
        "hot": {"top": [{"word": "乡村振兴", "count": 4}, {"word": "数字经济", "count": 3}]},
        "by_type": [{"type": "一般项目", "count": 16}, {"type": "青年项目", "count": 8}],
    }
    plan = {"findings": [], "count": 0}
    enrich_roster_chart_plan(plan, roster, ["donut", "wordcloud"])
    types = [(f.get("chart") or {}).get("type") for f in plan["findings"]]
    assert "donut" in types
    assert "wordcloud" in types
    assert "wordcloud" not in (plan.get("wanted_charts_missing") or [])


def test_one_row_clear_roster_enters_insight():
    rs = _rs(
        ["项目名称", "项目类别", "学校名称", "学科门类"],
        [{
            "项目名称": "西藏文化传承与铸牢中华民族共同体意识研究",
            "项目类别": "青年基金项目",
            "学校名称": "西藏民族大学",
            "学科门类": "民族学",
        }],
    )
    assert not _reject_short_roster(rs)
    roster = build_roster_insights(None, [rs], cfg=Config())
    assert roster.get("active")
    assert (roster.get("school") or {}).get("total") == 1
    names = [x.get("name") for x in ((roster.get("school") or {}).get("top") or [])]
    assert "西藏民族大学" in names


def test_weird_headers_enter_roster():
    rs = _rs(
        ["单位全称", "课题题目", "资助类型", "研究方向", "申报人"],
        [
            {"单位全称": "省社会科学院", "课题题目": "共同富裕示范区的政策工具组合研究",
             "资助类型": "重点", "研究方向": "公共管理", "申报人": "韩雪"},
            {"单位全称": "某师范大学", "课题题目": "乡村教育振兴的教师流动机制",
             "资助类型": "青年", "研究方向": "教育学", "申报人": "柳青"},
            {"单位全称": "某财经大学", "课题题目": "数字人民币试点的消费效应评估",
             "资助类型": "一般", "研究方向": "应用经济", "申报人": "乔岩"},
        ],
    )
    assert _looks_like_roster_columns(rs)
    assert not _reject_short_roster(rs)
    roster = build_roster_insights(None, [rs], cfg=Config())
    assert roster.get("active")
    assert (roster.get("school") or {}).get("total") == 3


def test_reader_focus_answers_theme_without_hot():
    rows = []
    titles = [
        "新疆中小学生中华民族共同体意识培育路径研究",
        "南疆民歌中铸牢中华民族共同体意识要素的发掘研究",
        "数字经济与区域协调发展研究",
        "乡村振兴与县域治理现代化研究",
    ]
    schools = ["伊犁师范大学", "新疆科技学院", "新疆师范大学", "石河子大学"]
    for i, (title, school) in enumerate(zip(titles, schools)):
        rows.append({
            "序号": str(i + 1),
            "项目名称": title,
            "学校名称": school,
            "项目类别": "专项项目",
            "所在学科": "民族学",
        })
    rs = _rs(["序号", "项目名称", "学校名称", "项目类别", "所在学科"], rows)
    base = build_roster_insights(None, [rs], cfg=Config())
    assert base.get("active")
    scene = {
        "id": "moe_special_border",
        "priority_outputs": ["region", "by_type", "school"],
        "de_emphasize_axes": ["hot", "disc_keywords"],
        "summary_tone": "专项覆盖与区域均衡",
        "requirements": "结论先回答哪些学校在铸牢中华民族共同体意识或相关主题上项目更多",
    }
    hidden = emphasize_roster(dict(base), scene)
    assert not (hidden.get("hot") or {}).get("top")
    focused = attach_reader_focus(
        hidden, [rs], scene["requirements"],
    )
    facts = focused.get("focus_facts") or []
    assert facts, "弱化热点轴后仍应从题名回答单位×主题"
    fact = facts[0]
    assert fact["total"] >= 2
    names = {s["name"]: s["count"] for s in fact.get("schools") or []}
    assert names.get("伊犁师范大学") == 1
    assert names.get("新疆科技学院") == 1
    text = (focused.get("conclusions") or [{}])[0].get("text") or ""
    assert "伊犁师范大学" in text
    assert "新疆科技学院" in text


def test_hex_title_falls_back_to_filename():
    raw = "<C1A2CFEEC3FBB5A5A3A8B4F2D3A1B8F1CABDA3A92E786C7378>"
    got = clean_document_title(raw, "2025年度教育部人文社会科学研究新疆项目立项一览表.pdf")
    assert "新疆" in got
    assert "C1A2" not in got
    assert "<" not in got


def test_analyze_one_row_roster_does_not_claim_missing_charts_done():
    header = ["项目名称", "项目类别", "学校名称", "学科门类"]
    body = [["西藏文化传承研究", "青年基金项目", "西藏民族大学", "民族学"]]
    model = DocumentModel(
        source_name="2025年度教育部人文社会科学研究西藏项目立项一览表.pdf",
        file_type="pdf",
        title="<C1A2CFEEC3FBB5A5A3A8B4F2D3A1B8F1CABDA3A92E786C7378>",
        paragraphs=[Paragraph(text="西藏项目立项一览表")],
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
    brief = apply_brief(default_options(), "请画饼图、折线图和词云")
    result = analyze(model, cfg, report_options=brief)
    roster = result.get("roster") or {}
    assert roster.get("active")
    assert "西藏民族大学" in str(((roster.get("school") or {}).get("top") or [{}])[0].get("name") or "")
    title = ((result.get("doc") or {}).get("title") or "")
    assert "西藏" in title
    assert "C1A2" not in title
    ro = result.get("report_options") or {}
    applied = " ".join(ro.get("brief_applied") or [])
    unapplied = " ".join(ro.get("brief_unapplied") or [])
    ctypes = [(f.get("chart") or {}).get("type") for f in ((result.get("chart_plan") or {}).get("findings") or [])]
    if "wordcloud" not in ctypes:
        assert "词云" in unapplied
        assert "图：词云" not in (ro.get("brief_applied") or [])
    if "donut" not in ctypes:
        assert "饼" in unapplied or "环形" in unapplied
    if "line" not in ctypes:
        assert "折线" in unapplied
    assert "图：折线图" not in (ro.get("brief_applied") or []) or "line" in ctypes


def _app(tmp_path: Path):
    cfg = Config()
    cfg.output_dir = Path(tmp_path)
    return create_app(cfg)


def _sample_bytes(stem: str) -> bytes:
    lines = ["| 序号 | 项目名称 | 学校名称 | 项目类别 | 所在学科 |", "| --- | --- | --- | --- | --- |"]
    for i in range(8):
        kind = "面上项目" if i < 5 else "青年项目"
        lines.append(f"| {i+1} | {stem}数字经济研究{i} | 郑州大学 | {kind} | 管理学 |")
    return (f"# {stem}\n\n" + "\n".join(lines)).encode("utf-8")


def test_batch_async_accepts_scene_and_keeps_health(tmp_path):
    client = TestClient(_app(tmp_path))
    files = [
        ("files", ("a.md", _sample_bytes("甲"), "text/markdown")),
        ("files", ("b.md", _sample_bytes("乙"), "text/markdown")),
    ]
    data = {
        "llm_mode": "off",
        "allow_rule_only": "1",
        "async_job": "1",
        "requirements": "重点看青年项目",
        "report_options": '{"scenario":{"id":"provincial_ss_draft","priority_outputs":["school","by_type","hot"],"summary_tone":"本省拟立项格局与研究方向"}}',
    }
    res = client.post("/api/analyze_batch", files=files, data=data)
    assert res.status_code == 200
    body = res.json()
    assert body.get("async") is True
    assert body.get("job_id")
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json().get("ok") is True
    job = None
    for _ in range(80):
        st = client.get("/api/analyze/status/" + body["job_id"])
        assert st.status_code == 200
        job = st.json()
        if job.get("status") in {"done", "error"}:
            break
        time.sleep(0.25)
    assert job and job.get("status") == "done", job
    assert job.get("ok") is True
    assert job.get("report_url")
    applied = " ".join((job.get("report_options") or {}).get("brief_applied") or job.get("brief_applied") or [])
    assert "青年" in applied or "青年" in str(job.get("requirements") or "") or job.get("rows")


def test_weird_header_csv_is_not_flattened_into_one_row(tmp_path):
    csv_path = Path(tmp_path) / "weird.csv"
    csv_path.write_text(
        "单位全称,课题题目,资助类型,研究方向,申报人\n"
        "省社会科学院,共同富裕示范区的政策工具组合研究,重点,公共管理,韩雪\n"
        "某师范大学,乡村教育振兴的教师流动机制,青年,教育学,柳青\n"
        "某财经大学,数字人民币试点的消费效应评估,一般,应用经济,乔岩\n",
        encoding="utf-8-sig",
    )
    from docviz.extractors import extract_file
    from docviz.analyzers.entities import extract_entities
    from docviz.planner import build_recordsets

    cfg = Config()
    cfg.llm.enabled = False
    cfg.llm.extract_resolve = False
    model = extract_file(csv_path, cfg)
    header = model.tables[0].rows[0]
    assert header[:5] == ["单位全称", "课题题目", "资助类型", "研究方向", "申报人"]
    assert len(model.tables[0].rows) == 4
    ents = extract_entities(model, cfg)
    rss = build_recordsets(model, ents, {"entities": ents}, cfg)
    roster = build_roster_insights(None, rss, cfg=cfg)
    assert roster.get("active")
    assert (roster.get("school") or {}).get("total") == 3
