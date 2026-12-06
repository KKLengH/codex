"""AI 学术可读性自评：模型给自己生成的报告打 0–100 分。

失败或未配置模型时静默降级为规则估算（标注 source=rules），不阻断报告生成。
"""

from __future__ import annotations

import re
from typing import Any


_SYSTEM = """你是学术写作可读性评审。你会看到一份「文档可视化分析报告」的摘要与结构线索。
请站在「会用这份报告做学术研究的学生或老师」视角，评估自己能否读懂这份报告。
只输出 JSON：{"score": 0到100的整数, "reason": "不超过40字的中文理由"}。
评分维度：结构是否清晰、摘要是否可理解、证据与结论是否可对照、术语是否过载。
不要客套；分数要有区分度，不要一律给 90。"""


def _clip(s: Any, n: int = 400) -> str:
    t = re.sub(r"\s+", " ", str(s or "")).strip()
    return t if len(t) <= n else t[: n - 1] + "…"


def _heuristic(result: dict) -> dict:
    """无模型时的规则估算：综合句长可读性、摘要长度、结构线索。"""
    read = result.get("readability") or {}
    base = read.get("index")
    try:
        score = int(base) if base is not None else 72
    except (TypeError, ValueError):
        score = 72
    insights = result.get("insights") or {}
    overview = str(insights.get("overview") or "")
    llm = result.get("llm") or {}
    summary = str(llm.get("summary") or overview or "")
    chapters = (result.get("doc") or {}).get("chapters") or []
    # 有清晰摘要加分；无章节结构略扣
    if len(summary) >= 40:
        score += 4
    elif len(summary) < 10:
        score -= 6
    if chapters:
        score += 3
    if (result.get("coverage") or {}).get("level") == "poor":
        score -= 12
    elif (result.get("coverage") or {}).get("level") == "partial":
        score -= 5
    score = max(0, min(100, int(round(score))))
    return {
        "score": score,
        "reason": "根据摘要完整度、章节结构与句长可读性估算",
        "source": "rules",
    }


def _pack_prompt(result: dict) -> str:
    doc = result.get("doc") or {}
    insights = result.get("insights") or {}
    llm = result.get("llm") or {}
    overview = insights.get("overview") or llm.get("summary") or ""
    points = llm.get("points") or insights.get("key_points") or []
    if isinstance(points, list):
        pts = "；".join(_clip(p, 80) for p in points[:5])
    else:
        pts = _clip(points, 200)
    chapters = doc.get("chapters") or []
    ch_bits = []
    for c in chapters[:8]:
        if isinstance(c, dict):
            ch_bits.append(str(c.get("title") or c.get("name") or "")[:40])
        else:
            ch_bits.append(str(c)[:40])
    modules = (result.get("report_options") or {}).get("modules") or []
    read = result.get("readability") or {}
    lines = [
        f"标题：{_clip(doc.get('title') or doc.get('name'), 120)}",
        f"类型：{_clip(doc.get('type'), 40)}",
        f"摘要：{_clip(overview, 360)}",
        f"要点：{_clip(pts, 280)}",
        f"章节线索：{_clip(' / '.join(x for x in ch_bits if x), 240) or '无'}",
        f"报告模块：{_clip('、'.join(modules) if modules else '默认全开', 120)}",
        f"句长可读性指数（规则）：{read.get('index', '无')}",
        f"覆盖度：{_clip((result.get('coverage') or {}).get('level'), 40)}",
    ]
    return "\n".join(lines)


def score_academic_readability(result: dict, cfg) -> dict:
    """返回 {score, reason, source}；永不抛出到外层。"""
    try:
        llm = getattr(cfg, "llm", None)
        audit = getattr(cfg, "llm_audit", None)
        ready = bool(llm and getattr(llm, "ready", False))
        # 网页主路径会开 extract / subject / summary；任一就绪即可自评
        use_llm = ready and bool(
            getattr(llm, "enabled", False)
            or getattr(llm, "subject_resolve", False)
            or getattr(llm, "extract_resolve", False)
        )
        if not use_llm:
            return _heuristic(result)

        from .llm_extract import chat_json

        user = "请为下面这份报告做学术可读性自评（0–100）：\n" + _pack_prompt(result)
        out = chat_json(_SYSTEM, user, cfg, temperature=0.2, audit=audit)
        if not isinstance(out, dict):
            return _heuristic(result)
        raw = out.get("score")
        try:
            score = int(round(float(raw)))
        except (TypeError, ValueError):
            return _heuristic(result)
        score = max(0, min(100, score))
        reason = _clip(out.get("reason") or "模型自评", 80)
        if audit is not None:
            audit["readability_score"] = score
            audit["readability_source"] = "llm"
        return {"score": score, "reason": reason, "source": "llm"}
    except Exception as exc:  # pragma: no cover — soft fail
        h = _heuristic(result)
        h["error"] = f"{type(exc).__name__}: {exc}"[:160]
        return h
