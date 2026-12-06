"""分析场景：优先级和口径要能把相近名单分开。不联网。"""

from fastapi.testclient import TestClient

from docviz.config import Config
from docviz.report.roster_templates import (
    ROSTER_TEMPLATES,
    emphasize_roster,
    hinted_columns,
    roster_overview,
    rules_parse,
    scene_by_id,
)
from docviz.web.routes import create_app


def _sample():
    return {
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


def test_scenes_are_questions_not_checkbox_packs():
    ids = [t["id"] for t in ROSTER_TEMPLATES]
    assert ids == [
        "provincial_ss_draft", "nssfc_annual", "nssfc_west",
        "moe_plan_youth", "moe_special_border", "case_or_merge", "custom",
    ]
    youth = scene_by_id("moe_plan_youth")
    border = scene_by_id("moe_special_border")
    assert youth["summary_tone"] == "高校项目结构与研究主题"
    assert border["summary_tone"] == "专项覆盖与区域均衡"
    assert youth["priority_outputs"][0] == "school"
    assert border["priority_outputs"][0] == "region"
    assert "pairs" not in scene_by_id("provincial_ss_draft")["roster_intent"]
    assert scene_by_id("provincial_ss_draft")["column_map"]["unit"] == "依托单位"
    assert "summary" in youth["default_modules"] and "charts" in youth["default_modules"]


def test_emphasis_changes_order_and_overview():
    youth = emphasize_roster(_sample(), scene_by_id("moe_plan_youth"))
    border = emphasize_roster(_sample(), scene_by_id("moe_special_border"))
    assert youth["section_order"][0] == "school"
    assert border["section_order"][0] == "region"
    assert youth["section_order"] != border["section_order"]
    assert roster_overview(youth).startswith("高校项目结构与研究主题")
    assert roster_overview(border).startswith("专项覆盖与区域均衡")
    assert "山东" in roster_overview(border)
    assert "阅读" not in roster_overview(youth)


def test_rules_keep_scene_tone_and_do_not_invent_columns():
    west = rules_parse("这是国社科西部项目")
    assert west["source"] == "rules"
    assert west["summary_tone"] == "西部专项的覆盖与集中度"
    assert west["priority_outputs"][0] == "region"
    assert west["column_map"] == {}
    named = rules_parse("教育部边疆专项，单位列叫学校名称，不要政策空白")
    assert named["column_map"] == {"unit": "学校名称"}
    assert named["summary_tone"] == "专项覆盖与区域均衡"
    assert "policy_gap" not in named["roster_intent"]
    assert hinted_columns("按单位排名") == {}


def test_parse_api_and_config_have_no_secrets():
    cfg = Config()
    cfg.llm.api_key = ""
    cfg.llm.base_url = ""
    cfg.llm.model = ""
    client = TestClient(create_app(cfg))
    res = client.post("/api/roster_template_parse", json={
        "text": "规划青年自筹，类别列叫项目类别",
        "llm_mode": "off",
    })
    body = res.json()
    assert body["ok"] and body["source"] == "rules"
    assert body["summary_tone"] == "高校项目结构与研究主题"
    assert body["priority_outputs"][0] == "school"
    assert body["column_map"] == {"type": "项目类别"}
    cfg_body = client.get("/api/config").json()
    assert cfg_body["roster_templates"][0]["id"] == "provincial_ss_draft"
    assert "api_key" not in str(cfg_body["roster_templates"])


def test_homepage_is_scene_not_checkbox_pack():
    html = open("docviz/web/index.html", encoding="utf-8").read()
    assert 'id="rosterBox"' not in html
    assert "当前场景" in html
    assert "分析场景" in html
    assert "只改版式，不改分析重点" in html
    assert "provincial_ss_draft" in html
    assert "moe_plan_youth" in html
    assert "高校项目结构与研究主题" in html
    assert "专项覆盖与区域均衡" in html
    assert "social_science_draft" not in html


if __name__ == "__main__":
    test_scenes_are_questions_not_checkbox_packs()
    test_emphasis_changes_order_and_overview()
    test_rules_keep_scene_tone_and_do_not_invent_columns()
    test_parse_api_and_config_have_no_secrets()
    test_homepage_is_scene_not_checkbox_pack()
    print("ok")
