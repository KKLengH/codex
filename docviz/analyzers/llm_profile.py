"""文档画像：让模型读完文档后回答"这是什么、该看什么"。

## 为什么需要这一层

抽取语义化之后，条款式文档（合同 / 法规 / 政策）的事实已经能抽出来了，
但**图表选型仍然只出元维度**（论述功能构成、信息密度、实体×情感交叉）。

原因不是 bug，是结构性的：这类文档没有表格 → triples 只有 4-5 条 →
显著性天然输给 1000+ 句的句子画像 → 图永远是"这份文档有多少句"。

**更深一层**：条款式文档的"分析"本来就不该是统计图。
一份国债发行通知，读者要知道的是「发行 550 亿、期限 182 天、10 月 27 日招标」，
不是「论述功能占 45%」。硬套统计图只会得到一堆正确但没用的图。

所以这一层输出两样东西：

1. **`key_elements`** —— 关键要素清单（标签 + 值 + 原文证据），
   报告里渲染成卡片，**不画图**；
2. **`analysis_dimensions`** —— 该按什么维度看，用来指导记录集重组
   （能组成排行就出图，组不成就只有卡片）。

## 硬边界

**模型只说"看什么"，不说"画什么"。**
图表选型仍然走本地九类伪图闸门（`findings.py`）——
这是项目里唯一一条从没被打破的纪律：模型最容易在"这张图说明什么"上编故事。

## 校验

每条 `key_elements` 都必须带 `evidence`（原文片段），且：
- `evidence` 必须是原文的子串；
- `value` 必须能在 `evidence` 里找到（数字只比数字）。

不通过就丢掉那一条，而不是整份放弃 —— 要素清单是增量信息，
丢一条不影响其他条。
"""

from __future__ import annotations

import json
import re

from ..config import Config
from .llm_extract import chat_json

_SYSTEM = ("你是严谨的文档分析助手。你只输出 JSON，不输出任何解释。"
           "你不编造原文没有的内容。")

_USER = """下面是文档的标题、章节结构和部分正文。

标题：{title}

章节结构：
{sections}

正文节选：
{body}

请判断三件事，输出 JSON：

{{
  "doc_type": "文档类型，用简短英文标识（notice / contract / report / policy / news / spec / other）",
  "what_it_is": "一句话说明这份文档是什么（不超过 40 字）",
  "key_elements": [
    {{"label": "要素名", "value": "要素值", "evidence": "原文里逐字出现的片段"}}
  ],
  "analysis_dimensions": [
    {{"name": "维度名", "type": "category 或 numeric", "examples": ["示例值1", "示例值2"]}}
  ],
  "suggested_focus": "如果只能看一个方面，该看什么（不超过 30 字）"
}}

规则：

1. **key_elements 最多 8 条，按重要性排序**。挑读者最该先知道的：
   金额、数量、期限、日期、责任主体、适用条件、关键比率。
2. **每条必须有 evidence**：必须是上面正文里**逐字出现**的片段（10-40 字），
   不许改写、不许拼接、不许翻译。
3. **value 必须是原文里出现过的字面值**，不要换算单位、不要计算、
   不要补全。原文写「550 亿元」就写「550 亿元」。
4. **不要给"该画什么图"**，只给"该看什么"。
5. `analysis_dimensions` 给 1-3 个。如果这份文档没有可比较的维度，
   返回空数组。
6. 如果文档是纯叙述、没有任何可量化要素，key_elements 返回空数组。
7. 只输出 JSON。"""

_MAX_BODY = 3000       # 正文节选上限（成本闸门）
_MAX_ELEMENTS = 8
_MAX_DIMS = 3
_ALLOWED_TYPES = {"notice", "contract", "report", "policy", "news", "spec", "other"}
# **模板类文档的填空位**。合同示范文本、表单、申请书大量使用 `＿＿＿＿元`、
# `____年__月__日`、`××` 这类占位符。模型会忠实地把它当"值"抽出来
# （校验也通过，因为占位符确实在原文里），于是读者看到「月工资 ＿＿＿＿元」。
# 不删掉它 —— 那会让"合同里有工资条款"这个信息消失；
# 标记成 pending，报告里显示"待填写"。
_PLACEHOLDER = re.compile(r"[＿_]{2,}|[×x]{2,}|（略）|\(略\)|待填|另行约定")


def _digits(s: str) -> str:
    return re.sub(r"[^\d.]", "", str(s or ""))


def _flat(s: str) -> str:
    return re.sub(r"\s+", "", str(s or ""))


def verify_element(el: dict, src_flat: str, src_digits: str) -> bool:
    """校验一条要素：evidence 必须在原文出现，value 必须能在 evidence 里找到。"""
    if not isinstance(el, dict):
        return False
    label = str(el.get("label") or "").strip()
    value = str(el.get("value") or "").strip()
    ev = str(el.get("evidence") or "").strip()
    if not label or not value or len(ev) < 4:
        return False
    if _flat(ev) not in src_flat:
        return False                      # 证据必须是原文子串（防编造）
    d = _digits(value)
    if d and len(d) >= 2:
        if d not in _digits(ev):
            return False                  # 数字必须出现在证据里
    elif _flat(value) not in _flat(ev):
        return False                      # 文本值也必须出现在证据里
    return True


def profile_document(title: str, sections: list[str], body: str,
                     cfg: Config) -> dict | None:
    """让模型给文档画像。不可用或校验全不过时返回 None。"""
    if not getattr(cfg.llm, "profile_ready", False):
        return None
    body = (body or "")[:_MAX_BODY]
    if len(_flat(body)) < 200:
        return None
    sec = "\n".join(f"- {s}" for s in (sections or [])[:20]) or "（未识别到章节）"
    try:
        out = chat_json(
            _SYSTEM,
            _USER.format(title=(title or "")[:80], sections=sec, body=body),
            cfg, float(getattr(cfg.llm, "profile_temperature", 0.0)),
            audit=getattr(cfg, "llm_audit", None),
        )
    except Exception:
        return None
    if not isinstance(out, dict):
        return None

    src_flat = _flat(body)
    src_digits = _digits(body)
    els = []
    for el in (out.get("key_elements") or [])[:_MAX_ELEMENTS]:
        if verify_element(el, src_flat, src_digits):
            val = str(el["value"]).strip()[:40]
            els.append({
                "label": str(el["label"]).strip()[:20],
                "value": val,
                "evidence": str(el["evidence"]).strip()[:60],
                # 值是填空占位符 → 标注"待填写"，不假装它是实际内容
                "pending": bool(_PLACEHOLDER.search(val)),
            })
    dims = []
    for d in (out.get("analysis_dimensions") or [])[:_MAX_DIMS]:
        if not isinstance(d, dict):
            continue
        name = str(d.get("name") or "").strip()
        if not name:
            continue
        dims.append({
            "name": name[:20],
            "type": "numeric" if str(d.get("type")) == "numeric" else "category",
            "examples": [str(x)[:16] for x in (d.get("examples") or [])[:4]],
        })
    dt = str(out.get("doc_type") or "other").strip().lower()
    return {
        "doc_type": dt if dt in _ALLOWED_TYPES else "other",
        "what_it_is": str(out.get("what_it_is") or "").strip()[:60],
        "key_elements": els,
        "analysis_dimensions": dims,
        "suggested_focus": str(out.get("suggested_focus") or "").strip()[:40],
        "elements_dropped": len(out.get("key_elements") or []) - len(els),
    }
