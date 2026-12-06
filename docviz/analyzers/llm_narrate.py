"""可选增强：给每张图配一两句"文字解读"。

设计边界（这是本项目 T5 红线的直接落地）：
    模型在这里**不做分析、不做推断、不补事实**，只做一件事——
    把规则已经算出来的结论句改写成通顺的中文。
    因此任何一条解读里的数字，都必须能在图的数据里找到出处；
    找到不出的数字 = 模型自己编的（T5），该条直接弃用并回退到规则原句。

输入只有图表计划（标题/口径/类别/数值），不喂正文——
喂正文会让模型忍不住去"结合全文"，那就会引入图里没有的东西。
"""

from __future__ import annotations

import json
import re

from ..config import Config

_SYSTEM = (
    "你是中文数据报告的配文编辑。你的唯一工作是把给定的统计结论改写为"
    "一两句通顺、专业的中文解读。\n"
    "严格约束：\n"
    "1. 只能使用【数据】中出现过的数字，禁止出现任何新的数字；\n"
    "2. 禁止推测原因、禁止给出建议、禁止外推到总体或其他文档；\n"
    "3. 必须点出比较关系（谁最多/最少、占多少、是最低的几倍、集中在哪）；\n"
    "4. 每句不超过 60 字，总共 1-2 句，不要小标题、不要项目符号；\n"
    "5. 只输出 JSON 数组，不要任何解释或代码块标记。"
)

_USER = """下面每张图给出了标题、口径、规则结论和图内数据。

{items}

输出格式（数组长度必须与图的个数相同，i 从 1 开始）：
[{{"i": 1, "text": "改写后的解读"}}]
"""

_MAX_CATS = 16          # 每张图最多把多少个类别喂给模型（控成本）
_MAX_TEXT = 90          # 单条解读字数上限，超了按句截断


def narrate_findings(findings: list[dict], cfg: Config) -> dict:
    """把规则结论改写为通顺中文。失败时整批回退，不改动 findings。"""
    llm = cfg.llm
    audit = getattr(cfg, "llm_audit", None)
    if not llm.ready:
        reason = "大模型未配置或未启用，解读保持规则生成"
        if audit is not None:
            audit["narration_error"] = reason
            audit.setdefault("last_error", reason)
        return {"applied": 0, "reason": reason}
    usable = [f for f in findings if f.get("claim") and f.get("chart")]
    if not usable:
        return {"applied": 0, "reason": "没有可改写的结论"}

    items, allowed = [], []
    for i, f in enumerate(usable, 1):
        card, nums = _fact_card(f)
        items.append(f"图{i}｜标题：{f.get('title', '')}\n"
                     f"口径：{f.get('basis', '')}\n"
                     f"规则结论：{f.get('claim', '')}\n"
                     f"数据：{card}")
        allowed.append(nums)

    payload = {
        "model": llm.model,
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": _USER.format(items="\n\n".join(items))},
        ],
        "temperature": 0.2,      # 配文要稳定，不要创造性
    }
    url = llm.base_url.rstrip("/")
    url += ("/chat/completions" if re.search(r"/v\d+$", url)
            else "/v1/chat/completions")
    headers = {"Authorization": f"Bearer {llm.api_key}",
               "Content-Type": "application/json"}

    if audit is not None:
        audit["requests"] = int(audit.get("requests") or 0) + 1
    try:
        import httpx
        with httpx.Client(timeout=llm.timeout) as client:
            resp = client.post(url, json=payload, headers=headers)
            if resp.status_code >= 400:
                detail = (resp.text or "")[:180]
                reason = f"调用大模型失败：HTTP {resp.status_code} {detail}".strip()
                if audit is not None:
                    audit["failed"] = int(audit.get("failed") or 0) + 1
                    audit["narration_error"] = reason
                    audit["last_error"] = reason
                return {"applied": 0, "reason": reason}
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            usage = data.get("usage") or {}
            if audit is not None:
                audit["tokens_in"] = int(audit.get("tokens_in") or 0) + int(usage.get("prompt_tokens") or 0)
                audit["tokens_out"] = int(audit.get("tokens_out") or 0) + int(usage.get("completion_tokens") or 0)
                audit["llm_calls"] = int(audit.get("llm_calls") or 0) + 1
    except Exception as exc:
        reason = f"调用大模型失败：{exc}"
        if audit is not None:
            audit["failed"] = int(audit.get("failed") or 0) + 1
            audit["narration_error"] = reason
            audit["last_error"] = reason
        return {"applied": 0, "reason": reason}

    parsed = _parse_array(content)
    if not parsed:
        reason = "返回内容无法解析，解读保持规则生成"
        if audit is not None:
            audit["narration_error"] = reason
            audit.setdefault("last_error", reason)
        return {"applied": 0, "reason": reason}

    applied, dropped = 0, 0
    for row in parsed:
        try:
            idx = int(row.get("i", 0)) - 1
        except (TypeError, ValueError):
            continue
        if not (0 <= idx < len(usable)):
            continue
        text = _clean(str(row.get("text", "")))
        if not text:
            continue
        # T5 守门：解读里的每个数字都必须能在图数据里找到出处
        if not _faithful(text, allowed[idx]):
            dropped += 1
            continue
        usable[idx]["claim"] = text
        usable[idx]["narration"] = "llm"
        applied += 1

    return {"applied": applied, "dropped": dropped, "model": llm.model}


def _fact_card(f: dict) -> tuple[str, set[str]]:
    """把图表数据压成一行文本，同时收集"允许出现的数字"字面形式。"""
    ch = f.get("chart") or {}
    cats = [str(c) for c in (ch.get("categories") or [])][:_MAX_CATS]
    series = ch.get("series") or []
    nums: set[str] = set()

    def add(v) -> None:
        for s in _forms(v):
            nums.add(s)

    parts = []
    for c in cats:
        add(c)                      # 类别名里可能带数字（"2023年"），也放行
    if len(series) == 1 and isinstance(series[0], dict):
        vals = series[0].get("data") or []
        pairs = [f"{c}={_fmt(v)}" for c, v in zip(cats, vals)]
        for v in vals:
            add(v)
        parts.append("、".join(pairs))
    else:
        for s in series:
            if not isinstance(s, dict):
                continue
            vals = s.get("data") or []
            for v in vals:
                add(v)
            parts.append(f"{s.get('name', '')}：" +
                         "、".join(f"{c}={_fmt(v)}" for c, v in zip(cats, vals)))
    # 规则结论与口径里的数字本来就合法（"前 3 项占 62%"这类派生量）
    for src in (f.get("claim"), f.get("basis")):
        for m in re.findall(r"\d+(?:\.\d+)?", str(src or "")):
            nums.add(m)
    return "；".join(p for p in parts if p)[:1200], nums


def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def _forms(v) -> list[str]:
    """同一个数字的不同合法写法：2533 / 2,533 / 2533.0 / 0.2533 / 25.33%。"""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return [_fmt(v)]
    out = {f"{f:g}", f"{f:.0f}", f"{f:.1f}", f"{f:.2f}", f"{f:,.0f}"}
    if f:                                   # 占比的百分数/小数互换
        out.add(f"{f * 100:g}")
        out.add(f"{f * 100:.1f}")
        out.add(f"{f / 100:g}")
    return [s for s in out if s]


_NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _faithful(text: str, allowed: set[str]) -> bool:
    """解读里出现的每个数字都必须在图数据里有出处，否则判为 T5 幻觉。"""
    for raw in _NUM_RE.findall(text):
        cand = raw.replace(",", "")
        ok = False
        for a in allowed:
            a2 = a.replace(",", "")
            try:
                if abs(float(cand) - float(a2)) < 1e-6:
                    ok = True
                    break
            except ValueError:
                if cand == a2:
                    ok = True
                    break
        if not ok:
            return False
    return True


def _clean(text: str) -> str:
    t = re.sub(r"\s+", " ", text).strip().strip('"')
    if len(t) > _MAX_TEXT:                  # 超长按句号切成前两句
        sents = re.split(r"(?<=[。！？])", t)
        t = ""
        for s in sents:
            if len(t) + len(s) > _MAX_TEXT:
                break
            t += s
        t = t or text[:_MAX_TEXT]
    return t


def _parse_array(content: str) -> list[dict]:
    t = re.sub(r"^```(?:json)?|```$", "", content.strip(), flags=re.M).strip()
    try:
        data = json.loads(t)
    except Exception:
        m = re.search(r"\[.*\]", t, re.S)
        if not m:
            return []
        try:
            data = json.loads(m.group(0))
        except Exception:
            return []
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []
