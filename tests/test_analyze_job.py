# -*- coding: utf-8 -*-
"""分析任务改为后台执行后，状态接口可查询，同步路径保持兼容。"""
from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from docviz.config import Config
from docviz.web.routes import create_app


def _app(tmp_path: Path):
    cfg = Config()
    cfg.output_dir = Path(tmp_path)
    return create_app(cfg)


def _sample_bytes() -> bytes:
    lines = ["| 序号 | 项目名称 | 学校名称 | 项目类别 | 所在学科 |", "| --- | --- | --- | --- | --- |"]
    for i in range(12):
        kind = "面上项目" if i < 8 else "后期资助"
        lines.append(f"| {i+1} | 数字经济研究{i} | 郑州大学 | {kind} | 管理学 |")
    return ("# 样本名单\n\n" + "\n".join(lines)).encode("utf-8")


def test_async_job_returns_immediately_and_health_stays_up(tmp_path):
    client = TestClient(_app(tmp_path))
    res = client.post(
        "/api/analyze",
        files={"file": ("sample.md", _sample_bytes(), "text/markdown")},
        data={"llm_mode": "off", "allow_rule_only": "1", "async_job": "1"},
    )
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
    assert job and job.get("status") == "done"
    assert job.get("ok") is True
    assert job.get("report_url")
    assert (job.get("result") or {}).get("roster")


def test_sync_analyze_still_works_for_internal_tests(tmp_path):
    client = TestClient(_app(tmp_path))
    res = client.post(
        "/api/analyze",
        files={"file": ("sample.md", _sample_bytes(), "text/markdown")},
        data={"llm_mode": "off", "allow_rule_only": "1"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body.get("ok") is True
    assert body.get("report_url")
    assert "job_id" not in body or body.get("async") in {None, False}
