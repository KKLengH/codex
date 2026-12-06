"""可选增强：调用 OpenAI 兼容接口生成摘要。未配置或调用失败时静默降级。"""

from __future__ import annotations

import json
import re

from ..config import Config
from ..models import DocumentModel

_PROMPT = """你是中文文档分析助手。请阅读以下文档内容，输出严格的 JSON，不要输出任何解释或代码块标记：
{{"summary": "120 字以内的中文摘要", "points": ["要点1", "要点2", "要点3", "要点4", "要点5"], "topics": ["主题词1", "主题词2", "主题词3"]}}

文档标题：{title}
文档正文（可能已截断）：
{body}
"""


def _bump(audit: dict | None, **kw) -> None:
    if audit is None:
        return
    for k, v in kw.items():
        if isinstance(v, (int, float)) and k in audit and isinstance(audit.get(k), (int, float)):
            audit[k] = int(audit.get(k) or 0) + int(v)
        else:
            audit[k] = v


def llm_summary(model: DocumentModel, cfg: Config) -> dict:
    llm = cfg.llm
    audit = getattr(cfg, "llm_audit", None)
    if not llm.enabled:
        # 归位开关是独立的，不能因为只开了归位就说"未启用大模型增强"——
        # 事实明细表里明明有「大模型」来源标签，两处会自相矛盾。
        if getattr(llm, "subject_resolve", False):
            return {
                "available": False,
                "reason": "摘要由规则统计生成；大模型仅用于论元归位（要连摘要一起开：DOCVIZ_LLM_ENABLED=1）",
            }
        return {
            "available": False,
            "reason": "未启用大模型增强（可在 config.json 或环境变量 DOCVIZ_LLM_ENABLED=1 开启）",
        }
    if not llm.ready:
        reason = "大模型配置不完整：需要同时提供 base_url、api_key、model"
        _bump(audit, summary_error=reason, last_error=reason)
        return {
            "available": False,
            "reason": reason,
        }

    body = model.text()[: llm.max_input_chars]
    prompt = _PROMPT.format(title=model.title or model.source_name, body=body)
    payload = {
        "model": llm.model,
        "messages": [
            {"role": "system", "content": "你是严谨的中文文档分析助手，只输出 JSON。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": llm.temperature,
    }
    # DeepSeek / OpenAI 兼容：base_url 可能已带 /v1
    base = llm.base_url.rstrip("/")
    url = base + ("/chat/completions" if re.search(r"/v\d+$", base) else "/v1/chat/completions")
    headers = {
        "Authorization": f"Bearer {llm.api_key}",
        "Content-Type": "application/json",
    }

    _bump(audit, requests=1)
    try:
        import httpx

        with httpx.Client(timeout=llm.timeout) as client:
            resp = client.post(url, json=payload, headers=headers)
            if resp.status_code >= 400:
                detail = (resp.text or "")[:180]
                reason = f"调用大模型失败：HTTP {resp.status_code} {detail}".strip()
                _bump(audit, failed=1, summary_error=reason, last_error=reason)
                return {"available": False, "reason": reason}
            data = resp.json()
        content = data["choices"][0]["message"]["content"]
        usage = data.get("usage") or {}
        if audit is not None:
            audit["tokens_in"] = int(audit.get("tokens_in") or 0) + int(usage.get("prompt_tokens") or 0)
            audit["tokens_out"] = int(audit.get("tokens_out") or 0) + int(usage.get("completion_tokens") or 0)
            audit["llm_calls"] = int(audit.get("llm_calls") or 0) + 1
            audit["summary_ok"] = 1
    except Exception as exc:
        reason = f"调用大模型失败：{exc}"
        _bump(audit, failed=1, summary_error=reason, last_error=reason)
        return {"available": False, "reason": reason}

    parsed = _parse_json(content)
    if not parsed:
        reason = "大模型返回内容无法解析为 JSON，已回退到规则摘要"
        _bump(audit, failed=1, summary_error=reason, last_error=reason)
        return {"available": False, "reason": reason}
    return {
        "available": True,
        "model": llm.model,
        "summary": parsed.get("summary", ""),
        "points": parsed.get("points", [])[:6],
        "topics": parsed.get("topics", [])[:5],
    }


def _parse_json(text: str) -> dict | None:
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    try:
        return json.loads(text)
    except Exception:
        match = re.search(r"\{.*\}", text, re.S)
        if match:
            try:
                return json.loads(match.group(0))
            except Exception:
                return None
    return None
