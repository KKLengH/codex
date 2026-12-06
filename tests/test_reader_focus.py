# -*- coding: utf-8 -*-
"""用户原话应改变名单报告侧重点，而不只是识别图类型。不强制联网。"""
from __future__ import annotations

from docviz.analyzers.llm_narrative import write_analysis, _pack
from docviz.analyzers.roster_insight import attach_reader_focus, build_roster_insights, conclusions
from docviz.config import Config
from docviz.planner.records import RecordSet, _profile
from docviz.report.briefs import apply_brief, filter_findings_by_topics
from docviz.report.options import default_options, parse_report_options
from docviz.report.roster_templates import emphasize_roster, roster_overview


def _rs():
    schools = ["山东大学", "北京大学", "复旦大学", "武汉大学", "郑州大学", "南京大学"]
    types = ["面上项目", "青年项目", "重点项目"]
    discs = ["管理学", "经济学", "教育学"]
    rows = []
    for i in range(36):
        title = "数字经济与乡村振兴研究%d" % i if i % 4 == 0 else "文化传承与治理研究%d" % i
        rows.append({
            "序号": str(i + 1),
            "项目名称": title,
            "学校名称": schools[i % len(schools)],
            "项目类别": types[i % len(types)],
            "所在学科": discs[i % len(discs)],
            "立项年份": str(2021 + (i % 4)),
            "经费(万元)": str(50 + i),
        })
    rs = RecordSet(name="名单", source="table", columns=list(rows[0].keys()), rows=rows)
    _profile(rs)
    return rs


def test_brief_reorders_priority_and_hides_funding():
    opts = default_options()
    opts["scenario"] = {
        "id": "provincial_ss_draft",
        "priority_outputs": ["school", "hot", "disc_keywords"],
        "summary_tone": "高校项目结构与研究主题",
    }
    out = apply_brief(opts, "重点看青年项目和地域均衡，少谈经费")
    pri = (out.get("scenario") or {}).get("priority_outputs") or []
    assert pri[0] in {"by_type", "region"}
    assert "by_type" in pri[:2] or pri[0] == "by_type"
    assert "region" in pri[:3]
    assert "经费" in (out.get("hide_topics") or [])
    assert any("经费" in x for x in ((out.get("scenario") or {}).get("de_emphasize") or []))
    assert "青年项目" in (out.get("scenario") or {}).get("requirements", "")
    assert "少谈：经费" in (out.get("brief_applied") or [])
    assert any("原话已交给模型" in x for x in (out.get("brief_applied") or []))


def test_brief_keeps_reader_question_for_llm():
    out = apply_brief(default_options(), "结论先回答哪几所高校在数字经济上最强")
    sc = out.get("scenario") or {}
    assert "数字经济" in sc.get("requirements", "")
    assert (sc.get("priority_outputs") or [None])[0] == "school"
    assert out.get("user_brief") and "数字经济" in out["user_brief"]
    parsed = parse_report_options(out, strict_empty=False)
    assert "数字经济" in (parsed.get("scenario") or {}).get("requirements", "")


def test_attach_reader_focus_cross_tab():
    rs = _rs()
    roster = build_roster_insights(None, [rs], cfg=Config())
    assert roster.get("active")
    focused = attach_reader_focus(
        roster, [rs], "结论先回答哪几所高校在数字经济上最强",
    )
    facts = focused.get("focus_facts") or []
    assert facts
    assert any(f.get("term") == "数字经济" for f in facts)
    fact = next(f for f in facts if f.get("term") == "数字经济")
    assert fact["total"] >= 1
    assert fact["schools"]
    titles = [c.get("title") for c in (focused.get("conclusions") or [])]
    assert titles and titles[0] == "读者关注"
    assert "数字经济" in (focused.get("conclusions") or [])[0]["text"]


def test_two_briefs_change_overview_and_order():
    rs = _rs()
    base = build_roster_insights(None, [rs], cfg=Config())
    a = apply_brief(default_options(), "重点看青年项目和地域均衡，少谈经费")
    b = apply_brief(default_options(), "结论先回答哪几所高校在数字经济上最强")
    ra = attach_reader_focus(
        emphasize_roster(dict(base), a["scenario"]), [rs], a["user_brief"],
    )
    rb = attach_reader_focus(
        emphasize_roster(dict(base), b["scenario"]), [rs], b["user_brief"],
    )
    oa, ob = roster_overview(ra), roster_overview(rb)
    assert oa != ob
    assert "青年项目" in oa or (ra.get("section_order") or [None])[0] == "by_type"
    assert (ra.get("section_order") or [None])[0] in {"by_type", "region"}
    assert (rb.get("section_order") or [None])[0] == "school"
    assert "数字经济" in ob
    assert "数字经济" not in oa
    ca = [c.get("title") for c in (ra.get("conclusions") or [])]
    cb = [c.get("title") for c in (rb.get("conclusions") or [])]
    assert ca and ca[0] == "读者关注"
    assert cb and cb[0] == "读者关注"
    assert "青年项目" in (ra.get("conclusions") or [])[0]["text"]
    assert "数字经济" in (rb.get("conclusions") or [])[0]["text"]


def test_filter_hides_funding_charts():
    findings = [
        {"title": "各高校的经费(万元)对比", "dim": "经费(万元)", "claim": "南开大学以416万元最高", "chart": {"unit": "万元"}},
        {"title": "高校分布", "dim": "高校", "claim": "郑州大学 5 项", "chart": {"unit": "项"}},
    ]
    kept = filter_findings_by_topics(findings, ["经费"])
    assert len(kept) == 1
    assert kept[0]["title"] == "高校分布"


def test_write_analysis_prompt_includes_brief(monkeypatch=None):
    captured = {}

    def fake_chat(system, user, cfg, **kwargs):
        captured["system"] = system
        captured["user"] = user
        return {"sections": [{
            "title": "读者关注",
            "text": "题名含数字经济的有6项，山东大学2项居首。青年项目共8项。江苏尚未单独给出数字经济交叉。数据不足以判断经费差异。这里补足长度以保证校验通过。",
        }]}

    import docviz.analyzers.llm_narrative as nar

    def _run():
        orig = None
        try:
            import docviz.analyzers.llm_extract as ext
            orig = ext.chat_json
            ext.chat_json = fake_chat
        except Exception:
            pass
        # also patch local import path by injecting module attr
        import sys
        import types
        fake_mod = types.ModuleType("docviz.analyzers.llm_extract")
        fake_mod.chat_json = fake_chat
        sys.modules["docviz.analyzers.llm_extract"] = fake_mod
        try:
            roster = {
                "school": {"total": 24, "distinct": 6, "top": [{"name": "山东大学", "count": 4}]},
                "by_type": [{"type": "青年项目", "count": 8, "words": []}],
                "region": {"regions": [{"region": "山东", "count": 8}, {"region": "北京", "count": 4}], "coverage": 100},
                "hot": {"top": [{"word": "数字经济", "count": 6}]},
                "focus_facts": [{
                    "term": "数字经济", "total": 6,
                    "schools": [{"name": "山东大学", "count": 2}],
                    "regions": [{"region": "山东", "count": 3}],
                }],
                "scenario": {
                    "priority_outputs": ["school", "hot"],
                    "requirements": "结论先回答哪几所高校在数字经济上最强",
                    "de_emphasize": ["经费对比与金额"],
                },
                "user_brief": "结论先回答哪几所高校在数字经济上最强",
            }
            cfg = Config()
            cfg.llm.extract_resolve = True
            cfg.llm.base_url = 'http://example.invalid'
            cfg.llm.api_key = 'test'
            cfg.llm.model = 'dummy'
            out = write_analysis(roster, cfg)
            assert captured.get("user")
            assert "读者最想知道" in captured["user"]
            assert "数字经济上最强" in captured["user"]
            assert "不要展开" in captured["user"] and "经费" in captured["user"]
            assert "固定的四段模板" in captured["system"] or "【读者最想知道】" in captured["system"]
            packed, allowed = _pack(roster)
            assert "读者关注「数字经济」相关项数" in packed
            assert "6" in allowed
            return out
        finally:
            if orig is not None:
                import docviz.analyzers.llm_extract as ext
                ext.chat_json = orig

    _run()


if __name__ == "__main__":
    test_brief_reorders_priority_and_hides_funding()
    test_brief_keeps_reader_question_for_llm()
    test_attach_reader_focus_cross_tab()
    test_two_briefs_change_overview_and_order()
    test_filter_hides_funding_charts()
    test_write_analysis_prompt_includes_brief()
    print("ok")
