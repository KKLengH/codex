# -*- coding: utf-8 -*-
"""不足 10 项的真实名单类别也应出现在统计里。"""
from __future__ import annotations

from docviz.analyzers.roster_insight import build_roster_insights
from docviz.config import Config
from docviz.planner.records import RecordSet, _profile


def _rs():
    rows = []
    schools = ["郑州大学", "山东大学", "清华大学"]
    for i in range(20):
        rows.append({
            "序号": str(len(rows) + 1),
            "项目名称": "数字经济与治理研究%d" % i,
            "学校名称": schools[i % 3],
            "项目类别": "面上项目",
            "所在学科": "管理学",
        })
    for i in range(12):
        rows.append({
            "序号": str(len(rows) + 1),
            "项目名称": "乡村振兴专题研究%d" % i,
            "学校名称": schools[i % 3],
            "项目类别": "青年项目",
            "所在学科": "经济学",
        })
    for i in range(6):
        rows.append({
            "序号": str(len(rows) + 1),
            "项目名称": "后期资助书稿修订%d" % i,
            "学校名称": schools[i % 3],
            "项目类别": "后期资助",
            "所在学科": "历史学",
        })
    rs = RecordSet(name="名单", source="table", columns=list(rows[0].keys()), rows=rows)
    _profile(rs)
    return rs


def test_small_roster_types_stay_in_stats():
    roster = build_roster_insights(None, [_rs()], cfg=Config())
    types = {x["type"]: x for x in (roster.get("by_type") or [])}
    assert types["面上项目"]["count"] == 20
    assert types["青年项目"]["count"] == 12
    assert types["后期资助"]["count"] == 6
    assert types["后期资助"].get("small") is True
    assert sum(x["count"] for x in types.values()) == 38
    text = " ".join(c.get("text") or "" for c in (roster.get("conclusions") or []))
    assert "后期资助" in text or "4 种类别" in text or "38 项" in text
    assert "共 3 种类别、32 项" not in text
