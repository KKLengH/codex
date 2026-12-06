"""探针：让大模型**直接抽取事实**，而不是只补主体。

回答一个架构问题：跨文档适配性的瓶颈，能不能靠"把模型从修补者换成抽取者"解决？

现在的架构是「规则定位数值 → 模型补主体」：
  * 规则负责"哪些字符是数值"，于是 `级`/`百帕` 不在单位表就整类漏抽；
  * 区间 `250～300毫米` 被拆成两个数；负数 `下降1.8%` 抽成 `1.8`；
  * 序数 `第30号台风`、坐标 `北纬22.2度`、括号 `(45米/秒)` 都要靠规则一条条排除。
  这些"规则补不完"的东西，本质上都是**语义判断**，不是字面判断。

本探针换成「模型抽取 → 规则字面校验」：
  1. 模型对每个句子输出事实清单，每项给 value / unit / subject 三个**字面片段**；
  2. 本地逐项校验：这三个片段必须都能在原文里逐字找到，且 unit 必须紧邻 value；
  3. 校验不过的直接丢弃 —— 所以**忠实性不依赖模型**，模型编的数进不来。

用法：
    python tests/eval/probe_llm_extract.py            # 跑全部探针句
    python tests/eval/probe_llm_extract.py --raw      # 同时打印模型原始输出
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from docviz.config import Config  # noqa: E402

# 每句都来自真实留出文档，各带一个"规则搞不定"的语义难点。
CASES = [
    ("领域单位 + 序数 + 坐标 + 括号",
     "今年第30号台风“蔷琵”(强台风级)的中心23日05时位于台湾省台北市东南方向约405公里的洋面上，"
     "就是北纬22.2度，东经124.0度，中心附近最大风力14级(45米/秒)，中心最低气压为950百帕。"),
    ("区间（连字符）",
     "预计，“蔷琵”将以每小时20-25公里的速度继续向西北方向移动，强度缓慢减弱。"),
    ("区间（波浪号）+ 超过型",
     "上述地区大部平均气温下降4～6℃，新疆北部部分地区降温超过10℃。"),
    ("区间在括号内",
     "新疆北疆西部山区、沿天山地区和伊犁河谷南部等地部分地区有暴雪(10～18毫米)。"),
    ("影响传导（两个数同一句）",
     "9月份，工业生产者出厂价格中，生产资料价格同比上涨6.5%，"
     "影响工业生产者出厂价格总水平上涨约5.07个百分点。"),
    ("负值 / 下降方向",
     "生活资料价格下降0.1%，影响工业生产者出厂价格总水平下降约0.03个百分点。"
     "其中，食品价格下降1.8%，衣着价格下降1.2%。"),
    ("同值多事实（20=10+10）",
     "本届长江韬奋奖共评选出20位拟获奖人员，其中长江系列10名，韬奋系列10名。"),
]

_SYSTEM = "你是严谨的中文信息抽取助手，只输出 JSON，不输出任何解释。"

_USER = """下面每个编号给出一个中文句子。请抽出句中**全部可计量的事实**（数值及其描述对象）。

每条事实输出四个字段：
- "value"：数值的字面片段，必须与原文一字不差。
- "unit"：计量单位的字面片段，必须与原文一字不差；没有单位就填空串。
- "subject"：这个数值描述的对象，必须是原文中的连续片段，一字不改。
- "direction"：数值的方向，只能是 "增" / "减" / ""（无方向）。

抽取规则（都是语义判断，不要靠字面模式猜）：
1. **什么算计量单位**：由语境决定，不限于常见单位。例如"风力14级"的"级"、"气压950百帕"的
   "百帕"、"温度-3摄氏度"的"摄氏度"都是单位。
2. **区间是一个事实，不是两个**。"20-25公里""4～6℃""10～18毫米"各自只算一条，
   value 写完整区间字面（如 "20-25"），不要拆成两条。
3. **序数不是度量值**。"第30号台风""第19届""一等奖"里的数字不抽。
4. **坐标不是计量事实**。经纬度（"北纬22.2度""东经124.0度"）不抽。
5. **括号里的补充说明**：如果括号内是对前一个数值的单位换算或补充（如"14级(45米/秒)"），
   以括号外的为准，括号内不另算一条。
6. **方向**：涨/增/提高/上升 → "增"；跌/降/减少/下降 → "减"。数值本身照原文写正数即可，
   不要自己加负号。
7. 若句中没有任何可计量事实，返回空数组。

输出严格 JSON 数组，长度与输入句子数一致：
[{{"id": 1, "facts": [{{"value": "14", "unit": "级", "subject": "中心附近最大风力", "direction": "增"}}]}}]

输入：
{items}
"""


def _endpoint(base_url: str) -> str:
    base = base_url.rstrip("/")
    return base + ("/chat/completions" if re.search(r"/v\d+$", base)
                   else "/v1/chat/completions")


def _call(items: str, cfg: Config) -> list[dict]:
    llm = cfg.llm
    payload = {
        "model": llm.model,
        "messages": [{"role": "system", "content": _SYSTEM},
                     {"role": "user", "content": _USER.format(items=items)}],
        "temperature": 0.0,
    }
    url = _endpoint(llm.base_url)
    headers = {"Authorization": f"Bearer {llm.api_key}",
               "Content-Type": "application/json"}
    try:
        import httpx
        with httpx.Client(timeout=llm.timeout) as c:
            r = c.post(url, json=payload, headers=headers)
            r.raise_for_status()
            body = r.json()
    except ImportError:
        import urllib.request
        req = urllib.request.Request(
            url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=llm.timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    content = body["choices"][0]["message"]["content"]
    m = re.search(r"\[.*\]", content, re.S)
    if not m:
        raise ValueError(f"未返回 JSON 数组：{content[:200]}")
    return json.loads(m.group(0))


def _verify(sent: str, fact: dict) -> tuple[bool, str]:
    """本地字面校验：三个片段必须都能在原文找到，且 unit 紧邻 value。"""
    val = str(fact.get("value") or "").strip()
    unit = str(fact.get("unit") or "").strip()
    subj = str(fact.get("subject") or "").strip()
    if not val:
        return False, "value 为空"
    pos = sent.find(val)
    if pos < 0:
        return False, f"value {val!r} 不在原文（幻觉）"
    if unit:
        if unit not in sent:
            return False, f"unit {unit!r} 不在原文"
        # 单位必须紧跟在数值后面（允许中间有空格）
        tail = sent[pos + len(val): pos + len(val) + len(unit) + 3]
        if unit not in tail:
            return False, f"unit {unit!r} 未紧邻 value"
    if not subj:
        return True, "subject 为空（记为未指明）"
    if subj not in sent:
        return False, f"subject {subj!r} 不在原文（幻觉）"
    return True, ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", action="store_true")
    args = ap.parse_args()

    cfg = Config.load()
    if not (cfg.llm.base_url and cfg.llm.api_key and cfg.llm.model):
        print("未配置大模型（base_url / api_key / model），无法运行探针。")
        return 1

    items = "\n".join(f"{i}. {sent}" for i, (_tag, sent) in enumerate(CASES, 1))
    data = _call(items, cfg)
    if args.raw:
        print(json.dumps(data, ensure_ascii=False, indent=1))

    by_id = {}
    for obj in data:
        if isinstance(obj, dict):
            try:
                by_id[int(obj.get("id"))] = obj.get("facts") or []
            except (TypeError, ValueError):
                continue

    tot = ok = 0
    print(f"\n模型：{cfg.llm.model}　探针句：{len(CASES)}\n")
    for i, (tag, sent) in enumerate(CASES, 1):
        facts = by_id.get(i, [])
        print(f"── [{i}] {tag}")
        print(f"   句：{sent[:76]}{'…' if len(sent) > 76 else ''}")
        if not facts:
            print("   模型：抽出 0 条")
            continue
        for f in facts:
            tot += 1
            good, why = _verify(sent, f)
            ok += 1 if good else 0
            mark = "✓" if good else "✗"
            print(f"   {mark} value={f.get('value')!r} unit={f.get('unit')!r} "
                  f"subj={f.get('subject')!r} dir={f.get('direction')!r}"
                  + ("" if good else f"  ← {why}"))
    print(f"\n字面校验通过 {ok}/{tot}　（不通过 = 模型编了原文没有的片段，会被本地丢弃）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
