"""可选增强：让大模型**直接抽取事实**，补规则漏掉的那一类。

为什么需要它（与 `llm_subject` 的区别）：

* `llm_subject`：数值由规则定位，模型只回答"这个数在说谁"。
  它救不了"数值压根没被抽出来"的情况 —— `4～6℃`（`℃` 不在单位表）、
  `下降1.8%`（负值被丢）、`10～18毫米`（区间只抽到右端）。
* 本模块：模型自己决定"句子里哪些是可计量事实"，连数值一起给。
  这样"什么算单位 / 什么算区间 / 什么算序数 / 什么算坐标"这些**语义判断**
  交给模型，不再靠往词表里加词。

但**忠实性不能交给模型**，所以每一条输出都要过本地字面校验：
  value / unit / subject 三个片段必须都能在原文里逐字找到，且 unit 必须紧邻 value。
校验不过的直接丢弃 —— 模型编的数字进不来。实测探针里模型 16 条编了 1 条
（`405公里` 的主体把原文的"23日05时"省掉了），就是被这道校验拦下的。

设计原则与 `llm_subject` 一致：静默降级、默认关闭、磁盘缓存、失败不影响主流程。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

from ..config import DEFAULT_EXTRACT_MAX_CHARS, Config
from ..nlp.units import parse_num  # noqa: F401  (保持与规则同一套数值口径)

_SYSTEM = "你是严谨的中文信息抽取助手，只输出 JSON，不输出任何解释。"

# prompt 版本进缓存键，否则改 prompt 仍命中旧答案，A/B 失效（踩过）
# e5 试过"一句多物 + 列表对齐"的显式规则，实测**更差**：型号句把谓语吞进主体
# （`声谷 A3 开启降噪后续航`），价格列表也从一一对齐退化成统一「三款产品售价」。
# prompt 规则会互相干扰 —— 一次只加一条、必须 A/B（这是第 3 次踩到）。
_PROMPT_VER = os.environ.get("DOCVIZ_EXTRACT_PROMPT", "e4").strip() or "e4"

_USER = """下面每个编号给出一个中文句子。请抽出句中**全部可计量的事实**（数值及其描述对象）。

每条事实输出四个字段：
- "value"：数值的字面片段，必须与原文一字不差。
- "unit"：计量单位的字面片段，必须与原文一字不差；没有单位就填空串。
- "subject"：这个数值描述的对象，必须是原文中的连续片段，一字不改。
- "direction"：数值的方向，只能是 "增" / "减" / ""（无方向）。

抽取规则（都是语义判断，不要靠字面模式猜）：
1. **什么算计量单位**：由语境决定，不限于常见单位。例如"风力14级"的"级"、"气压950百帕"
   的"百帕"、"温度-3摄氏度"的"摄氏度"、"涨5个基点"的"个基点"都是单位。
2. **区间是一个事实，不是两个**。"20-25公里""4～6℃""10～18毫米"各自只算一条，
   value 写完整区间字面（如 "20-25"），不要拆成两条。
3. **序数不是度量值**。"第30号台风""第19届""一等奖"里的数字不抽。
4. **坐标不是计量事实**。经纬度（"北纬22.2度""东经124.0度"）不抽。
5. **括号里的补充说明**：如果括号内是对前一个数值的单位换算或补充（如"14级(45米/秒)"），
   以括号外的为准，括号内不另算一条。
6. **方向**：涨/增/提高/上升/扩大 → "增"；跌/降/减少/下降/收窄 → "减"。
   数值本身照原文写正数即可，不要自己加负号。
7. **subject 必须是原文连续片段**：不要省略、不要补字、不要概括。宁可短一点也不要改写。
8. **日期不是计量事实**（"2026年5月18日""2026年"）；但**期限是**（"不少于30日"）。
9. **编号不是计量事实**（备案号、文号、证件号、标准号、电话、邮编）。
10. 若句中没有任何可计量事实，返回空数组。

输出严格 JSON 数组，长度与输入句子数一致：
[{{"id": 1, "facts": [{{"value": "14", "unit": "级", "subject": "中心附近最大风力", "direction": "增"}}]}}]

输入：
{items}
"""

_CACHE_FILE = ".llm_extract_cache.json"
# 区间：两端都得是数字，连接符取中文区间符与短横（`2026-10` 这类日期由"后跟单位"排除）
_RANGE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*(?:[~～—–]|至|到|[-－])\s*(\d+(?:[.,]\d+)?)\s*$")

# 时间点单位。这几个单位天然歧义：`2035年` 是时间点，`3年` 是期限；
# `2月24日` 是日期，`30日` 是期限。只能看上下文形态，不能看单位名。
_TIME_UNITS = {"年", "月", "日", "天", "时", "点", "号", "周", "星期", "秒"}
# 日期 / 时间点形态。窗口里出现即判定为时间点。
_DT_WIN = re.compile(
    r"(?:19|20)\d{2}\s*年"
    r"|\d{1,2}\s*月\s*\d{1,2}\s*日"
    r"|\d{1,2}\s*[时点]\s*\d{0,2}\s*分?"
)

# 整段就是一个日期 / 时间点：不该产出任何"事实"。
# 模型会在 prompt 规则 7 之外仍然抽日期（`2026年5月18日` → 2026 / 5 / 18 三条），
# 所以验证器要有兜底 —— 拦"形态"是本地的事，拦"语义"才是 prompt 的事。
_DATE_ONLY = re.compile(
    r"^\s*(?:"
    r"(?:19|20)\d{2}\s*年(?:\s*\d{1,2}\s*月)?(?:\s*\d{1,2}\s*日)?"
    r"|\d{1,2}\s*月\s*\d{1,2}\s*日"
    r"|\d{4}\s*[-/]\s*\d{1,2}(?:\s*[-/]\s*\d{1,2})?"
    r")\s*$"
)


def _is_timepoint(sent: str, pos: int, end: int) -> bool:
    """这个数值+单位在原文里是"时间点"（日期/时刻）还是"时长"？

    `2035年`（时间点）与 `3年`（期限）、`24日`（日期）与 `30日`（期限）
    字面完全同形，唯一区别在上下文：前者前后还有年月日/时分，后者没有。
    判据只看原文窗口，可复核。
    """
    win = sent[max(0, pos - 4): min(len(sent), end + 4)]
    return bool(_DT_WIN.search(win))

# ------------------------------------------------------------------ 带上下文的 prompt
#
# 为什么要上下文（这是"技术规格主体全丢"的直接原因）：
# 产品参数页的写法是「标签在上、数值在下」——
#     裸机重量（带桨叶）[1]
#     DJI Mavic 3E：915 克
# 只送单句时，模型看不到标签，只能凭同批其它句子猜；而猜对了也会被本地校验拦下
# （`最大上升速度` 不在当前句里）。补上【上文】后两类问题一起消失。
#
# 关键约束：**数值必须来自本段，主体可以来自上文**。所以校验器不能把
# "subject 必须在 sent 里"当成铁律 —— 证据范围是"上文窗口 + 本段"，
# 但数值和单位的锚点仍死守本段。否则会把上文的数当成本段的数（更糟的错）。
_USER_CTX = """下面每个编号给出一段中文文字，可能带【上文】和【本段】两部分。

请只从【本段】抽出**全部可计量的事实**。【上文】只有一个用途：
当【本段】里的数值没有明确描述对象时，用【上文】里的小标题作为 subject。
若某个编号没有【上文】，就按单段处理。

每条事实输出四个字段：
- "value"：数值的字面片段，必须与【本段】原文一字不差。
- "unit"：计量单位的字面片段，必须与【本段】原文一字不差；没有单位就填空串。
- "subject"：这个数值描述的对象。取值顺序：
    ① 本段冒号前的标签（"DJI Mavic 3E：915 克" → "DJI Mavic 3E"）；
    ② 本段自身的**名词性**描述短语；
    ③ 【上文】是字段名/小标题时用它（表单、参数表几乎都是"标签在上、值在下"）。
  必须是原文中的连续片段，一字不改，不要概括、不要补字。
  **不能当 subject 的东西**：介词短语（"自本公告发布之日起"）、时间状语
  （"起7个工作日内"）、编号或章节号（"标项 1""标项一""第一包"）。
  遇到这类，先退回到【上文】的标签；上文也没有，就把短语里的核心名词提出来
  （"…之日起7个工作日内" → "期限"），**不要把整段状语抄下来**。
  主体写成"自本公告发布之日起"这种，等于没写主体 —— 它回答不了"这是什么"。
- "direction"：数值的方向，只能是 "增" / "减" / ""（无方向）。

抽取规则（都是语义判断，不要靠字面模式猜）：
1. **什么算计量单位**：由语境决定，不限于常见单位。"级""百帕""个基点""毫克"
   "日""个工作日""分钟"都是单位。
   **期限类表述是事实**："不少于30日" → value 30、unit "日"；
   "60个工作日内" → value 60、unit "个工作日"。不要因为"日"像日期就跳过。
2. **区间是一个事实，不是两个**。"20-25公里""4～6℃"各只算一条，value 写完整区间字面。
3. **序数不是度量值**。"第30号台风""第19届""一等奖"里的数字不抽。
   脚注编号（"裸机重量[1]"里的 1）不抽。
4. **坐标不是计量事实**（"北纬22.2度""东经124.0度"）。
5. 一段里有多个数值时逐条输出，共用同一个 subject。
6. **方向**：涨/增/提高/上升/扩大 → "增"；跌/降/减少/下降/收窄 → "减"。
   数值本身照原文写正数，不要自己加负号。
7. **日期不是计量事实**。"2026年5月18日""2026年""5月18日"这类时间点不抽
   —— 时间是坐标，不是度量值。但**期限要抽**："不少于30日"（unit "日"）、
   "3年内"（unit "年"）、"60个工作日内"（unit "个工作日"）是持续时长，属于事实。
   判别：能回答"多久"的是期限，能回答"哪天"的是日期。
8. **编号不是计量事实**。备案号、文号、证件号、标准号、电话、邮编、网站标识码
   都不抽（"京ICP备05070218号""国办发〔2026〕12号""GB/T 12345""bm01000001"）。
9. 若本段没有任何可计量事实，返回空数组。

输出严格 JSON 数组，长度与输入编号数一致：
[{{"id": 1, "facts": [{{"value": "915", "unit": "克", "subject": "DJI Mavic 3E", "direction": ""}}]}}]

输入：
{items}
"""


def _cache_path(cfg: Config) -> Path:
    try:
        base = Path(cfg.output_dir)
    except Exception:
        base = Path.cwd()
    return base / _CACHE_FILE


def _load_cache(path: Path) -> dict:
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _save_cache(path: Path, cache: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    except Exception:
        pass


def _sent_key(model: str, sent: str, ctx: str = "") -> str:
    """缓存键必须带上下文 —— 同一句话在不同上文下，主体答案本来就不同。
    只用 sent 建键会让"最大上升速度"被"最大下降速度"的缓存污染。"""
    raw = f"{model}\x00{_PROMPT_VER}\x00{ctx}\x00{sent}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def _endpoint(base_url: str) -> str:
    base = base_url.rstrip("/")
    return base + ("/chat/completions" if re.search(r"/v\d+$", base)
                   else "/v1/chat/completions")


def _parse_array(content: str) -> list[dict]:
    m = re.search(r"\[.*\]", content, re.S)
    if not m:
        raise ValueError(f"模型未返回 JSON 数组：{content[:160]}")
    data = json.loads(m.group(0))
    if not isinstance(data, list):
        raise ValueError("返回的不是数组")
    return data


def _call_once(items: str, cfg: Config, with_ctx: bool = False,
               audit: dict | None = None) -> list[dict]:
    llm = cfg.llm
    tmpl = _USER_CTX if with_ctx else _USER
    payload = {
        "model": llm.model,
        "messages": [{"role": "system", "content": _SYSTEM},
                     {"role": "user", "content": tmpl.format(items=items)}],
        "temperature": float(getattr(llm, "extract_temperature", 0.0) or 0.0),
    }
    url = _endpoint(llm.base_url)
    headers = {"Authorization": f"Bearer {llm.api_key}",
               "Content-Type": "application/json"}
    try:
        import httpx
    except ImportError:
        import urllib.request
        req = urllib.request.Request(
            url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=llm.timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        _record_usage(audit, body)
        return _parse_array(body["choices"][0]["message"]["content"])

    with httpx.Client(timeout=llm.timeout) as client:
        resp = client.post(url, json=payload, headers=headers)
        resp.raise_for_status()
        data = resp.json()
    _record_usage(audit, data)
    return _parse_array(data["choices"][0]["message"]["content"])


def chat_json(system: str, user: str, cfg: Config,
              temperature: float = 0.0,
              audit: dict | None = None) -> dict | list:
    """通用的一次 JSON 调用。表格结构解析等场景复用这一层。

    与 `_call_once` 的区别：那个把 prompt 模板写死在函数里（只服务于事实抽取），
    这个接受任意 system + user，返回解析后的 JSON 对象或数组。

    `audit`：传进来就把 token 用量累加进去（`tokens_in` / `tokens_out` / `llm_calls`）。
    **不记 token，用户问"这一下花了我多少钱"就只能靠估** —— 那是"能不能放心
    给别人用"的关键一环，所以这一层统一记。

    **不做重试**——重试策略由调用方决定（批量场景需要不同的退避）。
    """
    llm = cfg.llm
    payload = {
        "model": llm.model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "temperature": float(temperature),
    }
    url = _endpoint(llm.base_url)
    headers = {"Authorization": f"Bearer {llm.api_key}",
               "Content-Type": "application/json"}
    try:
        import httpx
        with httpx.Client(timeout=llm.timeout) as client:
            resp = client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
    except ImportError:
        import urllib.request
        req = urllib.request.Request(
            url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=llm.timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    _record_usage(audit, data)
    content = data["choices"][0]["message"]["content"]
    m = re.search(r"[\[{].*[\]}]", content, re.S)
    if not m:
        raise ValueError(f"模型未返回 JSON：{content[:160]}")
    return json.loads(m.group(0))


def _record_usage(audit: dict | None, data: dict) -> None:
    """把一次响应的 token 用量累加进审计计数器。

    OpenAI 兼容接口（DeepSeek / 通义 / Kimi / Ollama）都在 `usage` 里返回
    `prompt_tokens` / `completion_tokens`。**没有 usage 就跳过，不猜**——
    猜出来的成本比不报更危险。
    """
    if audit is None:
        return
    u = data.get("usage") or {}
    try:
        audit["tokens_in"] = int(audit.get("tokens_in", 0)) + int(u.get("prompt_tokens") or 0)
        audit["tokens_out"] = int(audit.get("tokens_out", 0)) + int(u.get("completion_tokens") or 0)
        audit["llm_calls"] = int(audit.get("llm_calls", 0)) + 1
    except (TypeError, ValueError):
        pass


def _call_with_retry(items: str, cfg: Config, tries: int = 3,
                     with_ctx: bool = False,
                     audit: dict | None = None) -> list[dict]:
    last: Exception | None = None
    for i in range(tries):
        try:
            return _call_once(items, cfg, with_ctx, audit)
        except Exception as exc:
            last = exc
            if i + 1 < tries:
                time.sleep(1.5 * (i + 1))
    raise last if last else RuntimeError("调用失败")


def _verify(sent: str, fact: dict, ctx: str = "") -> tuple[bool, str]:
    """本地字面校验：三个片段必须都能在原文找到，且 unit 紧邻 value。

    这道校验是整套设计的地基 —— 它让"模型会不会编数字"不再是一个需要回答的问题。

    `ctx`（上文）只放宽 **subject** 的匹配范围，不放宽 value / unit：
    数值与单位必须落在本段，否则会把上文的数当成本段的数 —— 那比漏抽更糟，
    因为它看起来完全正常，只是每一条都挂错了段。

    这是「键值对」版式（标签在上、数值在下）能不能抽对主体的关键：
    `最大上升速度` 只出现在上一段，死守"subject 必须在 sent 里"会把正确答案判成幻觉。
    """
    val = str(fact.get("value") or "").strip()
    unit = str(fact.get("unit") or "").strip()
    subj = str(fact.get("subject") or "").strip()
    if not val:
        return False, "value 为空"
    if _DATE_ONLY.match(sent or ""):
        return False, "整段是日期，不是事实"
    pos = sent.find(val)
    if pos < 0:
        return False, "value 不在原文"
    if unit:
        if unit not in sent:
            return False, "unit 不在原文"
        tail = sent[pos + len(val): pos + len(val) + len(unit) + 3]
        if unit not in tail:
            return False, "unit 未紧邻 value"
        # 时间点 vs 期限：`2035年`/`24日` 是时间点，`3年`/`30日` 是期限。
        # 模型会把"2035年建成…"抽成 value=2035 unit=年 —— 数值忠实、unit 也忠实，
        # 但它不是"事实"，是一条日期。图里混进这种数，横轴会出现 2035 这种量级。
        if unit.strip() in _TIME_UNITS and _is_timepoint(sent, pos, pos + len(val) + len(unit)):
            return False, "时间点不是计量事实"
    else:
        # 没有单位、后面紧跟"年/月/日/时"→ 这是日期，不是度量值。
        # 模型会把"到2030年""比2025年""2026年2月24日16时前"里的数字当事实抽出来，
        # prompt 规则 7 已经说过不要，但它仍会漏 —— 形态判据必须在本地兜一层。
        # 真正的期限会带单位（"不少于30日"的 unit 是"日"），不会走到这里。
        tail = sent[pos + len(val): pos + len(val) + 2]
        if re.match(r"\s*(年|月|日|时|分|秒|号)", tail):
            return False, "数值后接时间单位，是日期不是度量"
    if subj:
        scope = f"{ctx}\n{sent}" if ctx else sent
        if subj not in scope:
            return False, "subject 不在原文"
    return True, ""


def _to_floats(val: str) -> list[float]:
    """把 value 字面转成数值列表。区间返回两端（gold 口径是两端各算一条）。"""
    m = _RANGE.match(val)
    if m:
        out = []
        for g in m.groups():
            try:
                out.append(float(g.replace(",", "")))
            except ValueError:
                pass
        return out
    try:
        return [float(val.replace(",", "").rstrip("%％"))]
    except ValueError:
        return []


def extract_facts(sentences: list[str], cfg: Config,
                  audit: dict | None = None,
                  contexts: dict[str, str] | None = None) -> list[dict]:
    """对句子批量抽取事实。

    `contexts`：句子 → 上文小标题。**只给"碎片段"配上下文**（短、无句末标点），
    叙述型文档的完整句子不配 —— 那只会白烧 token，还可能引入噪声。
    带上下文时走 `_USER_CTX`，校验范围同步放宽到「上文 + 本段」（仅对 subject）。

    返回 [{sent, raw, value, unit, subject, direction}]，全部**已过字面校验**。
    任何异常都吞掉并返回空列表，主流程不受影响。
    """
    if audit is not None:
        audit.update({"extract_candidates": len(sentences), "extract_requests": 0,
                      "extract_failed": 0, "extract_cache_hits": 0,
                      "extract_kept": 0, "extract_dropped": 0,
                      "extract_prompt": _PROMPT_VER,
                      "extract_model": (cfg.llm.model if cfg is not None else "")})
    if not sentences or cfg is None:
        return []
    llm = cfg.llm
    if not (llm.base_url and llm.api_key and llm.model):
        return []

    model = str(llm.model or "")
    cache_path = _cache_path(cfg)
    cache = _load_cache(cache_path)
    batch = max(1, int(getattr(llm, "extract_batch", 8) or 8))
    # 兜底值引用配置里的常量，**不在这里另写一个数字** ——
    # 两处各写一份，改一处忘一处，报告里显示的"预算"就会和实际行为对不上。
    budget = max(0, int(getattr(llm, "extract_max_chars",
                                DEFAULT_EXTRACT_MAX_CHARS)
                        or DEFAULT_EXTRACT_MAX_CHARS))

    # 按字符预算截断：超出预算的句子不问，规则结果照旧保留。
    # **这是"从头截断"，不是抽样** —— 尾部整段模型一眼都没看过。
    # 所以必须把截掉了多少如实报出去（见下面的 audit 字段）：
    # 一份 12.5 万字的财报，模型只看到前 24%，而报告里若一个字不提，
    # 读者会以为整份都被模型读过了。**静默降级比报错危险得多。**
    cjk = [s for s in sentences
           # 不含任何汉字的"句子"不是叙述，是表格被抽成竖排单列后的碎片（"1.2"）。
           # 这种句子模型也给不出主体，白花一次调用 —— 实测 6743 字的文档里
           # 这类碎片占了 444 个待抽句子中的大多数。
           if any("\u4e00" <= ch <= "\u9fff" for ch in s)]
    chars_total = sum(len(s) for s in cjk)
    work: list[str] = []
    used = 0
    for s in cjk:
        if used + len(s) > budget:
            break
        work.append(s)
        used += len(s)

    # 截断的账要记下来，供报告显式说明"模型看到了多少正文"。
    # 数字全是可复核的字符数，不做任何估算。
    if audit is not None:
        audit["extract_budget"] = budget
        audit["extract_chars_total"] = chars_total
        audit["extract_chars_used"] = used
        audit["extract_chars_skipped"] = max(0, chars_total - used)
        audit["extract_sent_total"] = len(cjk)
        audit["extract_sent_used"] = len(work)

    out: list[dict] = []
    todo: list[str] = []
    ctx_of: dict[str, str] = contexts or {}
    for s in work:
        ctx = ctx_of.get(s, "")
        k = _sent_key(model, s, ctx)
        if k in cache:
            if audit is not None:
                audit["extract_cache_hits"] += 1
            for f in cache[k] or []:
                good, _ = _verify(s, f, ctx)
                if good:
                    for v in _to_floats(str(f.get("value") or "")):
                        out.append({"sent": s, "raw": str(f.get("value")).strip(),
                                    "value": v, "unit": str(f.get("unit") or "").strip(),
                                    "subject": str(f.get("subject") or "").strip(),
                                    "direction": str(f.get("direction") or "").strip()})
        else:
            todo.append(s)

    chunks = [todo[i:i + batch] for i in range(0, len(todo), batch)]
    workers = max(1, int(getattr(llm, "extract_concurrency", 4) or 4))

    def _fmt(chunk: list[str]) -> tuple[str, bool]:
        """拼待抽取列表。chunk 里只要有一句带上文，整批就走带上下文的 prompt。"""
        lines: list[str] = []
        has_ctx = False
        for i, s in enumerate(chunk, 1):
            ctx = ctx_of.get(s, "")
            if ctx:
                has_ctx = True
                lines.append(f"{i}. 【上文】{ctx}\n   【本段】{s}")
            else:
                lines.append(f"{i}. {s}")
        return "\n".join(lines), has_ctx

    def _run(chunk: list[str]):
        items, has_ctx = _fmt(chunk)
        return chunk, _call_with_retry(items, cfg, with_ctx=has_ctx, audit=audit)

    if audit is not None:
        audit["extract_requests"] += len(chunks)

    # 并发跑，但**缓存与结果合并放在主线程**做，避免多线程同时写一个 dict。
    # 串行时 6743 字的文档要 63 秒，4 路并发降到 15 秒上下。
    from concurrent.futures import ThreadPoolExecutor, as_completed

    done = []
    if workers > 1 and len(chunks) > 1:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futures = {ex.submit(_run, c): c for c in chunks}
            for fut in as_completed(futures):
                try:
                    done.append(fut.result())
                except Exception:
                    if audit is not None:
                        audit["extract_failed"] += 1
    else:
        for c in chunks:
            try:
                done.append(_run(c))
            except Exception:
                if audit is not None:
                    audit["extract_failed"] += 1

    for chunk, res in done:
        by_id = {}
        for obj in res:
            if isinstance(obj, dict):
                try:
                    by_id[int(obj.get("id"))] = obj.get("facts") or []
                except (TypeError, ValueError):
                    continue
        for seq, sent in enumerate(chunk, 1):
            facts = by_id.get(seq) or []
            ctx = ctx_of.get(sent, "")
            cache[_sent_key(model, sent, ctx)] = facts
            for f in facts:
                if not isinstance(f, dict):
                    continue
                good, _why = _verify(sent, f, ctx)
                if not good:
                    if audit is not None:
                        audit["extract_dropped"] += 1
                    continue
                for v in _to_floats(str(f.get("value") or "")):
                    out.append({"sent": sent, "raw": str(f.get("value")).strip(),
                                "value": v, "unit": str(f.get("unit") or "").strip(),
                                "subject": str(f.get("subject") or "").strip(),
                                "direction": str(f.get("direction") or "").strip()})
    if done:
        _save_cache(cache_path, cache)     # 增量落盘，中断不丢已付费结果

    if audit is not None:
        audit["extract_kept"] = len(out)
    return out
