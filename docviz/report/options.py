"""Per-request report customization options (content modules, theme, density).

Validated independently of Config so concurrent requests never mutate shared state.
Missing / invalid input falls back to legacy defaults (all modules, original-ish order).
"""

from __future__ import annotations

import json
from typing import Any

# User-facing module ids. Order here is the legacy default when the client
# omits report_options entirely.
DEFAULT_MODULES: list[str] = [
    "summary",
    "metrics",
    "charts",
    "evidence",
    "structure",
]
ALLOWED_MODULES = frozenset(DEFAULT_MODULES)
ALLOWED_THEMES = frozenset({"paper", "business", "dark"})
ALLOWED_DENSITY = frozenset({"compact", "balanced", "detailed"})
# 名单分析轴。省略 roster_intent 表示全算；空列表表示用户明确一个都不选。
ROSTER_AXES: tuple[str, ...] = (
    "school", "region", "hot", "by_type", "disc_keywords", "pairs", "policy_gap",
)
_COLUMN_KEYS = ("unit", "type", "discipline", "title")


class ReportOptionsError(ValueError):
    """Raised when the client explicitly sends unusable options (e.g. empty modules)."""


def default_options() -> dict[str, Any]:
    return {
        "modules": list(DEFAULT_MODULES),
        "theme": "paper",
        "density": "balanced",
        "show_evidence": True,
        # None = 名单文档启用全部分析轴；列表 = 只算这些轴。
        "roster_intent": None,
        "column_map": {},
        "scenario": {},
    }


def _sanitize_modules(raw: Any) -> list[str]:
    if raw is None:
        return list(DEFAULT_MODULES)
    if not isinstance(raw, list):
        raise ReportOptionsError("modules 必须是字符串数组")
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            continue
        mid = item.strip().lower()
        if mid not in ALLOWED_MODULES or mid in seen:
            continue
        seen.add(mid)
        out.append(mid)
    return out


def _sanitize_intent(raw: Any) -> list[str] | None:
    """None / 缺省 → None（全轴）。列表则只保留合法轴，可为空。"""
    if raw is None:
        return None
    if not isinstance(raw, list):
        return None
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        key = item.strip().lower()
        if key in ROSTER_AXES and key not in out:
            out.append(key)
    return out


def _sanitize_scenario(raw: Any) -> dict[str, Any]:
    from .roster_templates import sanitize_scenario

    return sanitize_scenario(raw if isinstance(raw, dict) else None)


def _sanitize_column_map(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for key in _COLUMN_KEYS:
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            out[key] = val.strip()[:40]
    return out



_ALLOWED_CHARTS = frozenset({"heatmap", "bar-v", "bar-h", "bar", "donut", "wordcloud", "line"})


def _sanitize_charts(raw) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        if isinstance(item, str) and item.strip() in _ALLOWED_CHARTS and item.strip() not in out:
            out.append(item.strip())
    return out


def _sanitize_topics(raw) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        if isinstance(item, str) and item.strip() and item.strip() not in out:
            out.append(item.strip()[:20])
    return out


def parse_report_options(raw: Any, *, strict_empty: bool = True) -> dict[str, Any]:
    """Parse and sanitize report_options from JSON object / JSON string / None.

    - None / missing → legacy defaults (all modules on).
    - Explicit empty modules list → ReportOptionsError when strict_empty=True.
    - Unknown ids dropped; duplicates removed (first wins).
    - theme / density coerced to allowed values (fallback to default, not 400).
    """
    if raw is None or raw == "" or raw == {}:
        return default_options()

    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return default_options()
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ReportOptionsError(f"report_options 不是合法 JSON：{exc.msg}") from exc

    if not isinstance(raw, dict):
        raise ReportOptionsError("report_options 必须是 JSON 对象")

    # Prefer explicit ordered "modules"; also accept {order, enabled} from older UI.
    if "modules" in raw:
        modules = _sanitize_modules(raw.get("modules"))
    elif "order" in raw or "enabled" in raw:
        order = raw.get("order") or list(DEFAULT_MODULES)
        if not isinstance(order, list):
            order = list(DEFAULT_MODULES)
        enabled = raw.get("enabled") if isinstance(raw.get("enabled"), dict) else {}
        picked: list[str] = []
        seen: set[str] = set()
        for item in order:
            if not isinstance(item, str):
                continue
            mid = item.strip().lower()
            if mid not in ALLOWED_MODULES or mid in seen:
                continue
            if enabled and not enabled.get(mid, True):
                continue
            seen.add(mid)
            picked.append(mid)
        # also include enabled-true ids missing from order
        for mid, on in enabled.items():
            if on and isinstance(mid, str):
                m = mid.strip().lower()
                if m in ALLOWED_MODULES and m not in seen:
                    seen.add(m)
                    picked.append(m)
        modules = picked
    else:
        modules = list(DEFAULT_MODULES)

    if not modules:
        if strict_empty:
            raise ReportOptionsError("请至少选择一个报告内容模块")
        modules = list(DEFAULT_MODULES)

    theme = raw.get("theme", "paper")
    if not isinstance(theme, str) or theme.strip().lower() not in ALLOWED_THEMES:
        theme = "paper"
    else:
        theme = theme.strip().lower()

    density = raw.get("density", "balanced")
    if not isinstance(density, str) or density.strip().lower() not in ALLOWED_DENSITY:
        density = "balanced"
    else:
        density = density.strip().lower()

    show_evidence = raw.get("show_evidence", True)
    if not isinstance(show_evidence, bool):
        show_evidence = bool(show_evidence)

    result = {
        "modules": modules,
        "theme": theme,
        "density": density,
        "show_evidence": show_evidence,
        "user_brief": raw.get("user_brief", "") if isinstance(raw.get("user_brief", ""), str) else "",
        "brief_applied": raw.get("brief_applied", []) if isinstance(raw.get("brief_applied", []), list) else [],
        "brief_unapplied": raw.get("brief_unapplied", []) if isinstance(raw.get("brief_unapplied", []), list) else [],
        "roster_intent": _sanitize_intent(raw.get("roster_intent")) if "roster_intent" in raw else None,
        "column_map": _sanitize_column_map(raw.get("column_map")),
        "scenario": _sanitize_scenario(raw.get("scenario")),
        "wanted_charts": _sanitize_charts(raw.get("wanted_charts")),
        "hide_topics": _sanitize_topics(raw.get("hide_topics")),
    }
    return result


def options_for_template(opts: dict[str, Any] | None) -> dict[str, Any]:
    """Derive template helpers: show flags, CSS order map, etc."""
    base = opts or default_options()
    modules: list[str] = list(base["modules"])
    show = {m: (m in modules) for m in DEFAULT_MODULES}
    # CSS order: enabled modules get 1..n; hidden get large numbers (unused).
    order_index = {m: 100 + i for i, m in enumerate(DEFAULT_MODULES)}
    for i, m in enumerate(modules):
        order_index[m] = i + 1
    return {
        "modules": modules,
        "show": show,
        "order_index": order_index,
        "theme": base.get("theme", "paper"),
        "density": base.get("density", "balanced"),
        "show_evidence": bool(base.get("show_evidence", True)),
        "roster_intent": base.get("roster_intent", None),
        "column_map": base.get("column_map") or {},
        "scenario": base.get("scenario") or {},
        # 共现默认不展开；用户点了 pairs（或没指定轴=全要）才显示。
        "show_cooccurrence": (
            base.get("roster_intent", None) is None
            or "pairs" in (base.get("roster_intent") or [])
        ),
    }
