# -*- coding: utf-8 -*-
"""名单报告默认折叠「第一步：数据集」脚手架。"""
from __future__ import annotations

from pathlib import Path

from docviz.config import Config
from docviz.report.builder import render_report


def _result(active: bool) -> dict:
    return {
        "doc": {
            "name": "sample.md",
            "title": "样本名单",
            "type": "markdown",
            "meta": {},
            "warnings": [],
            "chapters": [],
        },
        "generated_at": "2026-11-08 00:58:00",
        "elapsed": 1,
        "overview": {},
        "keywords": {"top": [], "cloud": []},
        "phrases": {"top": []},
        "topics": {"topics": []},
        "readability": {"hist": []},
        "entities": {"counts": {}},
        "timeline": {"events": []},
        "sentiment": {},
        "insights": {"overview": "共 24 项", "structure": ""},
        "table_stats": None,
        "roster": {"active": True} if active else {},
        "chart_plan": {
            "roster_mode": active,
            "findings": [{"kind": "ranking", "title": "高校分布"}] if active else [],
            "recordsets": [
                {"name": "正文事实（主体 × 指标 × 数值）", "source": "triples", "columns": [], "note": "规则抽不到"},
                {"name": "表格 1", "source": "table", "columns": ["学校"], "rows": 24},
                {"name": "语义标度（定性描述 → 序数刻度）", "source": "text-stance", "columns": []},
            ],
        },
        "coverage": {"level": "good"},
    }


def test_roster_report_collapses_recordset_scaffold(tmp_path):
    cfg = Config()
    cfg.output_dir = Path(tmp_path)
    html = render_report(_result(True), cfg).read_text(encoding="utf-8")
    assert 'id="recordsets-debug"' in html
    assert "数据来源 / 调试" in html
    assert "<details" in html
    i = html.find('id="recordsets-debug"')
    j = html.find('id="recordsets-host"')
    k = html.find('id="findings-host"')
    assert 0 < i < j < k
    # findings stay visible; scaffold is inside the details block
    chunk = html[html.rfind("<details", 0, j): html.find("</details>", j)]
    assert 'id="recordsets-host"' in chunk
    assert "名单结构图表" in html


def test_non_roster_report_keeps_recordsets_open(tmp_path):
    cfg = Config()
    cfg.output_dir = Path(tmp_path)
    payload = _result(False)
    payload['chart_plan']['roster_mode'] = True
    payload['chart_plan']['findings'] = [{'kind': 'ranking', 'title': 'x'}]
    html = render_report(payload, cfg).read_text(encoding="utf-8")
    assert 'id="recordsets-debug"' not in html
    assert 'id="recordsets-host"' in html
    assert "数据来源 / 调试" not in html


def test_roster_report_collapses_facts_and_uses_real_charts(tmp_path):
    cfg = Config()
    cfg.output_dir = Path(tmp_path)
    payload = _result(True)
    payload["roster"]["school"] = {
        "caliber": "按立项数排序",
        "distinct": 2,
        "total": 5,
        "unit": "项",
        "type_labels": [],
        "top": [{"name": "郑州大学", "count": 5, "share": 20, "variants": 1, "by_type": []}],
        "all": [{"name": "郑州大学", "count": 5, "share": 20, "variants": 1, "by_type": []}],
    }
    payload["roster"]["by_type"] = [
        {"type": "面上项目", "count": 26, "words": []},
        {"type": "后期资助", "count": 6, "words": [], "small": True},
    ]
    payload["report_options"] = {"user_brief": "重点看青年项目和地域均衡"}
    html = render_report(payload, cfg).read_text(encoding="utf-8")
    assert 'id="facts-debug"' in html
    assert "事实明细 / 抽取核对" in html
    assert 'id="chart-roster-school"' in html
    assert 'id="chart-roster-type"' in html
    assert 'class="rk-bar"' not in html
    assert 'id="reader-focus-banner"' in html
    assert "按你的要求调整了重点" in html
    i = html.find('id="facts-debug"')
    j = html.find('id="m-facts"')
    assert 0 < i < j
    open_tag = html[html.rfind("<details", 0, i): i]
    assert " open" not in open_tag
