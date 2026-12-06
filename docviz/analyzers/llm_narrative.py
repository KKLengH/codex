"""用大模型把统计结果写成通顺的分析段落。

## 边界：模型只做"组织语言"，不做"判断"

参考文章里每节都有「数据发现 / 趋势判断 / 启示」。前两段人写得好，
但**模型也能写**——只要把边界划死：

| 能做 | 不能做 |
|---|---|
| 把 6 个数字组织成一段话 | 预测未来（"2027 年大概率上行"） |
| 说"A 是 B 的 1.5 倍" | 推断原因（"因为政策 X 所以 Y 增加"） |
| 说"前 5 占 37.6%，分布较分散" | 给建议（"申报者应把青年项目作为主赛道"） |

**分界线**：这句话能不能**只靠给定的数字**读出来。

- "管理学 367 项居首" → 能，直接读出来 ✅
- "学科分布较分散" → 能，从"前 5 占 37.6%"读出来 ✅
- "2027 年会继续上行" → **不能**，这是预测 ❌

## 校验：数字必须来自输入

每段生成后，抽出里面所有阿拉伯数字，逐个比对输入数据里的数字集合。
**有一个对不上，整段丢弃**——和事实抽取的 `_verify` 同一套纪律：
宁可少一段，不可多一个编出来的数。
"""

from __future__ import annotations

import json
import re

_MAX_SECTIONS = 7

_SYSTEM = """你是科研立项数据分析助手。用户会给你一份立项名单的统计结果，
你要把它写成通顺的分析段落。

【硬性要求，违反任何一条都算失败】
1. 只能使用用户给出的数字。**不要引入任何外部知识**（不要提政策文件、不要提年份趋势、
   不要提你知道的任何事实）。
2. **不要预测未来**（"明年会…""预计…""大概率…"这类一律不要写）。
3. **不要推断原因**（"因为…所以…""这反映了…""说明…背后是…"这类一律不要写）。
4. **不要给申报建议**（"申报者应…""建议关注…"这类一律不要写）。
5. 每句话都必须能由给定数据**直接支持**。做不到就写"数据不足以判断"。
6. 段落数量和主题以用户消息里的【只写这些维度】为准，不要改用固定的四段模板。
7. 若有【读者最想知道】，第一段必须先直接回答该问题（只用给定数字；不够就写"数据不足以判断"）。
   读者说少谈、不要展开的内容不要写。可使用「读者关注」开头的交叉统计。
8. 若数据里提供了「关注对象」「变化」「空白领域」，要用这些给定句子和数字补写对应段落：
   说明最该关注的单位和课题及理由（理由只能是数量关系，例如立项最多、比第二位多几项）；
   有多年份对比就写增减，没有就写“数据不足以判断同比变化”；
   空白只用给定的空白/薄弱/未见类别，不要编名单里没有的学校、课题或数字。
9. 数据里标明「信息量不足」的维度不要写，尤其不要把几乎同一省份的名单写成地域格局或区域均衡。
10. 原有的单位、类别、热点、学科等有信息量的结构仍可写，不要改成只剩三句套话。

只输出 JSON：{"sections": [{"title": "...", "text": "..."}]}"""


def _digits(s: str) -> set[str]:
    """抽出一段文字里的所有数字（去掉千分位和百分号）。"""
    out = set()
    for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", str(s or "")):
        v = m.group(0).replace(",", "")
        # 同时收原值和取整值：模型可能把 3578 写成 3,578，也可能写成 3578
        out.add(v)
        try:
            f = float(v)
            out.add(f"{f:.0f}")
            out.add(f"{f:.1f}")
            out.add(f"{f:.2f}")
        except ValueError:
            pass
    return out


def _pack(ins: dict) -> tuple[str, set[str]]:
    """把统计结果压成给模型看的文本 + 允许出现的数字集合。"""
    lines: list[str] = []
    allowed: set[str] = set()

    def add(label: str, value) -> None:
        s = f"{label}：{value}"
        lines.append(s)
        allowed.update(_digits(s))

    sc = ins.get("school") or {}
    if sc:
        add("立项总数", f"{sc.get('total', 0):,} 项")
        add("覆盖单位数", f"{sc.get('distinct', 0):,} 个")
        top = sc.get("top") or []
        if top:
            add("立项最多的单位", f"{top[0]['name']} {top[0]['count']} 项")
        if len(top) >= 10:
            t10 = sum(x["count"] for x in top[:10])
            add("前 10 个单位合计", f"{t10:,} 项，占 {t10 / sc['total'] * 100:.1f}%")

    for c in (ins.get("conclusions") or []):
        add(c.get("title", ""), c.get("text", ""))

    dk = ins.get("disc_keywords") or []
    if dk:
        add("学科数", f"{len(dk)} 个")
        add("前 5 个学科",
            "、".join(f"{d['discipline']} {d['count']}" for d in dk[:5]))
        tot = sum(d["count"] for d in dk)
        s5 = sum(d["count"] for d in dk[:5])
        add("前 5 个学科合计占比", f"{s5 / tot * 100:.1f}%")

    rg = ins.get("region") or {}
    if rg.get("regions"):
        add("省份分布前 3",
            "、".join(f"{r['region']} {r['count']}" for r in rg["regions"][:3]))
        add("地域识别覆盖率", f"{rg.get('coverage')}%")

    rr = ins.get("research_regions") or {}
    if rr.get("regions"):
        add("研究对象地域前 3",
            "、".join(f"{r['region']} {r['count']}" for r in rr["regions"][:3]))

    ht = ins.get("hot") or {}
    if ht.get("top"):
        add("热点词前 5",
            "、".join(f"{x['word']} {x['count']}" for x in ht["top"][:5]))

    # **学科指纹矩阵**：让模型能看出"哪些词跨学科、哪些词是某学科独有"。
    # 这是"学科差异"判断的唯一依据 —— 不给它这个，它只能泛泛而谈。
    if dk:
        for d in dk[:8]:
            sig = d.get("signature") or []
            if sig:
                add(f"{d['discipline']}的独特词",
                    "、".join(f"{s['word']}×{s['lift']}" for s in sig[:4]))

    for b in (ins.get("by_type") or []):
        add(f"{b['type']}项数", f"{b['count']} 项")
        if b.get("words"):
            add(f"{b['type']}热词前 3",
                "、".join(f"{w['word']} {w['count']}" for w in b["words"][:3]))

    for fact in (ins.get("focus_facts") or []):
        term = str(fact.get("term") or "").strip()
        if not term:
            continue
        add(f"读者关注「{term}」相关项数", f"{fact.get('total', 0)} 项")
        schools = fact.get("schools") or []
        if schools:
            add(f"读者关注「{term}」较多的单位",
                "、".join(f"{s.get('name')} {s.get('count')}" for s in schools[:5]))
        regions = fact.get("regions") or []
        if regions:
            add(f"读者关注「{term}」的省份分布前 3",
                "、".join(f"{r.get('region')} {r.get('count')}" for r in regions[:3]))

    findings = ins.get("business_findings") if isinstance(ins.get("business_findings"), dict) else {}
    for key, label in (("attention", "关注对象"), ("change", "变化"), ("gaps", "空白领域")):
        block = findings.get(key) or {}
        if isinstance(block, dict) and block.get("text"):
            add(label, block.get("text"))
    low = ins.get("low_info_axes") or {}
    if low:
        add("信息量不足的维度", "；".join(f"{k}：{v}" for k, v in low.items() if k != "school_chart"))
    if ins.get("short_roster"):
        add("短名单", f"仅 {ins.get('n_items', 0)} 项，不要叙述构成图或地域格局")
    years = ((ins.get("year") or {}).get("years") or [])
    if years:
        add("年份序列", "、".join(f"{y.get('year')}年{y.get('count')}项" for y in years))

    return "\n".join(lines), allowed


def _ok(text: str, allowed: set[str]) -> tuple[bool, str]:
    """校验：文字里的每个数字都必须能在输入数据里找到。"""
    if not text:
        return False, "太短"
    if len(text) < 40:
        if any(token in text for token in ("数据不足以判断", "无法判断", "样本过小")) and len(text) >= 16:
            pass
        else:
            return False, "太短"
    for bad in ("预计", "大概率", "明年", "将会", "建议", "应把", "有助于"):
        if bad in text:
            return False, f"含推测/建议词「{bad}」"
    got = _digits(text)
    if not got:
        return True, ""            # 一个数字都没有，说明是纯定性描述，放行
    miss = got - allowed
    # 允许 1 位小数以内的舍入：模型把 37.63 写成 37.6 算对
    real_miss = {x for x in miss
                 if not any(abs(float(x) - float(a)) < 0.06
                            for a in allowed if _isnum(a))}
    if real_miss:
        return False, f"数字不在输入里：{sorted(real_miss)[:4]}"
    return True, ""


def _isnum(s: str) -> bool:
    try:
        float(s)
        return True
    except (TypeError, ValueError):
        return False


_AXIS_FOCUS = (
    ("school", "单位格局"),
    ("disc_keywords", "学科差异"),
    ("hot", "研究热点"),
    ("region", "地域格局"),
    ("by_type", "类别对比"),
    ("pairs", "词语共现"),
    ("policy_gap", "政策空白"),
)


def write_analysis(ins: dict, cfg) -> dict:
    """把已选出的名单轴写成分析段。没配模型 / 校验不过时返回空，不编。

    只叙述 ins 里实际有的轴，不补字数、阅读时间或未选的维度。
    """
    if not getattr(cfg.llm, "extract_ready", False):
        return {}
    scene = ins.get("scenario") if isinstance(ins.get("scenario"), dict) else {}
    priority = [str(a) for a in (scene.get("priority_outputs") or []) if isinstance(a, str)]
    ordered = [(k, lab) for k, lab in _AXIS_FOCUS]
    if priority:
        rank = {key: i for i, key in enumerate(priority)}
        ordered.sort(key=lambda item: rank.get(item[0], len(priority) + 1))
    focus = [label for key, label in ordered if ins.get(key)]
    if not focus:
        return {}
    body, allowed = _pack(ins)
    if len(body) < 40:
        return {}
    tone = str(scene.get("summary_tone") or "").strip()
    de = [str(x).strip() for x in (scene.get("de_emphasize") or []) if str(x).strip()]
    brief = str(scene.get("requirements") or ins.get("user_brief") or "").strip()[:1000]
    low = ins.get("low_info_axes") or {}
    low_note = "；".join(str(v) for k, v in low.items() if k != "school_chart" and v)
    nsec = min(7, max(3, (len(priority) or len(focus)) + 2))
    guide = (
        "【必须补充的业务发现】关注对象、变化、空白领域（变化或空白若数据不足，明确写无法判断）。\n"
        + ("【也可以写这些已有结构，并按此顺序】" + "、".join(focus) + "。\n" if focus else "")
        + (f"摘要口径：{tone}。只复述给定数字，不要改成别的故事。\n" if tone else "")
        + ("不要展开：" + "；".join(de) + "。\n" if de else "")
        + ("【信息量不足，不要展开】" + low_note + "。\n" if low_note else "")
        + ("【读者最想知道】" + brief + "\n请先直接回答这个问题（只用上面给出的数字，尤其是「读者关注」开头的交叉统计）。把相关维度写在前面。\n" if brief else "")
        + "没有给出的维度不要写。不要写字数、句数、阅读分钟或情感。\n"
        + f"段数不超过 {nsec}。"
    )
    try:
        from .llm_extract import chat_json

        out = chat_json(_SYSTEM, f"【数据】\n{body}\n\n{guide}", cfg,
                        temperature=0.2,
                        audit=getattr(cfg, "llm_audit", None))
    except Exception:
        return {}
    if isinstance(out, dict):
        out = out.get("sections") or []
    if not isinstance(out, list):
        return {}

    kept, dropped = [], []
    for s in out[:_MAX_SECTIONS]:
        if not isinstance(s, dict):
            continue
        title = str(s.get("title") or "").strip()[:16]
        text = str(s.get("text") or "").strip()
        ok, why = _ok(text, allowed)
        if ok:
            kept.append({"title": title, "text": text})
        else:
            dropped.append({"title": title, "why": why, "text": text[:60]})
    return {"sections": kept, "dropped": dropped} if kept else {}
