# -*- coding: utf-8 -*-
"""大模型语言分析是网页分析的必选项。不联网。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from docviz.config import Config
from docviz.web.routes import create_app, resolve_web_llm_mode


def _bare_cfg() -> Config:
    cfg = Config()
    cfg.llm.api_key = ""
    cfg.llm.base_url = ""
    cfg.llm.model = ""
    cfg.llm.enabled = False
    return cfg


def _ready_cfg() -> Config:
    cfg = Config()
    cfg.llm.base_url = "https://example.invalid/v1"
    cfg.llm.api_key = "sk-test"
    cfg.llm.model = "demo-model"
    return cfg


def _sample_file():
    body = (
        "学校名称,项目名称,项目类别\n"
        "山东大学,数字经济与乡村振兴研究,青年项目\n"
        "北京大学,数字经济治理研究,一般项目\n"
        "复旦大学,乡村文化研究,重点项目\n"
    ).encode("utf-8")
    return {"file": ("demo.csv", body, "text/csv")}


def test_resolve_upgrades_off_and_subject_to_full():
    cfg = _ready_cfg()
    mode, err = resolve_web_llm_mode("off", False, cfg)
    assert err is None
    assert mode == "full"
    assert cfg.llm.enabled is True
    assert cfg.narration == "llm"
    assert cfg.llm.extract_resolve is True

    cfg = _ready_cfg()
    mode, err = resolve_web_llm_mode("subject", "", cfg)
    assert err is None
    assert mode == "full"
    assert cfg.llm.enabled is True
    assert cfg.narration == "llm"


def test_resolve_blocks_when_not_ready():
    cfg = _bare_cfg()
    mode, err = resolve_web_llm_mode("off", False, cfg)
    assert mode == "full"
    assert err and err.get("code") == "llm_required"
    assert "必须使用大模型" in err["message"]
    assert cfg.llm.enabled is False


def test_resolve_allow_rule_only_escape():
    cfg = _bare_cfg()
    mode, err = resolve_web_llm_mode("off", "1", cfg)
    assert err is None
    assert mode == "off"
    assert cfg.llm.enabled is False
    assert cfg.narration == "rule"
    assert cfg.llm.extract_resolve is False


def test_api_config_marks_llm_required():
    cfg = _ready_cfg()
    client = TestClient(create_app(cfg))
    body = client.get("/api/config").json()
    assert body["llm_required"] is True
    assert body["llm_default_level"] == "full"
    assert body["llm_default_on"] is True
    assert body["llm_ready"] is True
    raw = str(body)
    assert "sk-test" not in raw
    assert "api_key" not in raw
    assert body["llm_model"] == "demo-model"
    assert body["llm_base_url"] == "https://example.invalid/v1"


def test_analyze_rejects_without_model():
    client = TestClient(create_app(_bare_cfg()))
    res = client.post("/api/analyze", files=_sample_file(), data={"llm_mode": "off"})
    assert res.status_code == 400
    body = res.json()
    assert body.get("ok") is False
    assert body.get("code") == "llm_required"
    assert "必须使用大模型" in body.get("message", "")


def test_analyze_allow_rule_only_still_works():
    client = TestClient(create_app(_bare_cfg()))
    res = client.post(
        "/api/analyze",
        files=_sample_file(),
        data={"llm_mode": "off", "allow_rule_only": "1"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body.get("ok") is True
    assert body.get("llm_mode") == "off"


def test_analyze_batch_rejects_without_model():
    client = TestClient(create_app(_bare_cfg()))
    body = (
        "学校名称,项目名称,项目类别\n"
        "山东大学,数字经济研究,青年项目\n"
        "北京大学,乡村振兴研究,一般项目\n"
        "复旦大学,乡村文化研究,重点项目\n"
    ).encode("utf-8")
    res = client.post(
        "/api/analyze_batch",
        files=[
            ("files", ("a.csv", body, "text/csv")),
            ("files", ("b.csv", body, "text/csv")),
        ],
        data={"llm_mode": "off"},
    )
    assert res.status_code == 400
    payload = res.json()
    assert payload.get("ok") is False
    assert payload.get("code") == "llm_required"


def test_homepage_presents_llm_as_required():
    html = open("docviz/web/index.html", encoding="utf-8").read()
    assert "大模型语言分析" in html
    assert "大模型语言分析（必选）" not in html
    assert " · 必选" not in html
    assert "大模型语言分析是必选项" not in html
    assert "const mode = () => 'full'" in html
    assert "sessionLlmConfigured" in html
    assert "未配置 · 无法生成" in html
    assert "尚未配置可用模型" in html
    assert 'id="llmOn"' not in html
    assert "关闭 · 纯规则" not in html
    assert "会比纯规则慢一些" not in html
    assert "allow_rule_only" not in html
    drawer = html.find('id="rcDrawer"')
    adv = html.find('id="rcAdvancedLlm"')
    assert drawer > 0 and adv > drawer
    assert html.find('id="modelSelect"') < drawer
    assert html.find('id="modelDropdown"') < drawer
    for field in ("llmModelOverride", "llmBaseUrlOverride", "llmApiKeyOverride"):
        pos = html.find('id="' + field + '"')
        assert pos > adv, field


if __name__ == "__main__":
    test_resolve_upgrades_off_and_subject_to_full()
    test_resolve_blocks_when_not_ready()
    test_resolve_allow_rule_only_escape()
    test_api_config_marks_llm_required()
    test_analyze_rejects_without_model()
    test_analyze_allow_rule_only_still_works()
    test_analyze_batch_rejects_without_model()
    test_homepage_presents_llm_as_required()
    print("ok")
