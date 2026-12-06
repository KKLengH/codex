"""可选增强：论元归位 —— 把"这个数在说谁"这一步交给大模型。

设计要点（与探针 tests/eval/probe_llm_subject.py 同源，已在 21 份语料上验证）：

* **只替换归位，不替换定位**。数值仍由规则从原文抽出（`nlp/units.py`），
  大模型只回答"这个数值描述的对象是什么"。因此 T1 忠实性不依赖模型：
  prompt 里强制"答案必须是句中出现过的连续片段"，模型造不出原文没有的数。
* **静默降级**。未配置 / 调用失败 / 返回不合格式，一律返回 None，
  调用方保留规则结果。绝不让增强项把主流程拖垮。
* **默认关闭**。需要 `config.json` 里 `llm.subject_resolve: true`，
  或环境变量 `DOCVIZ_LLM_SUBJECT=1`。不配置时本模块一次网络请求都不发。
* **带磁盘缓存**。同一句子+数值只问一次，重跑不重复计费。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

from ..config import Config

_SYSTEM = "你是严谨的中文信息抽取助手，只输出 JSON，不输出任何解释。"

# v2 是针对 v1 暴露出的两类错误迭代出来的：
#   (a) 保留限定语 —— v1 会退化成上位概念（"双一流高校立项 7240 项" 答成 "立项"）
#   (b) 单位不是对象 —— v1 把"办结时限为 5 个工作日"答成"工作日"
_USER_V2 = """下面每条给出一个中文句子，以及句中出现的一个数值（用 <NUM> 标注它在句中的位置）。
请回答：**这个数值描述的对象是什么**，也就是"什么的数值"。

严格约束：
1. 答案必须是**该句中出现过的连续片段**，一字不改。禁止概括、禁止造词。
2. **保留限定语**：若对象带限定成分，必须一并保留，不要退化成上位概念。
   例："双一流高校立项 7240 项" → 答 "双一流高校"，不要答 "立项"。
   例："人工智能领域项目 1420 项" → 答 "人工智能"，不要答 "项目"。
3. **计量单位不是对象**：工作日、小时、分钟、元、公里、个百分点、项、个 都是单位，
   不是被描述的对象。例："办结时限为 5 个工作日" → 答 "办结时限"，不要答 "工作日"。
4. 若句中该数值确实没有明确描述对象，回答 "未指明"。不要硬凑。
5. 若数值本身是主语（如"35% 的合同被退回"），回答 "未指明"。

输出严格的 JSON 数组，长度与输入一致，不要多余字段：
[{{"id": 1, "subject": "双一流高校"}}, {{"id": 2, "subject": "未指明"}}]

输入：
{items}
"""

# v4 = v2 + 两条结构规则（在留出集上 A/B 后保留的那两条）。
# 曾经还加过一条"量词后没有名词时，取量词前最近的偏正短语"，
# 实测把"国补的补贴标准"带偏成"产品扣除各环节优惠后最终销售价格"，
# 净收益为负，已删除 —— 这类"最近短语"启发式会和"保留限定语"打架。
_USER_V4 = """下面每条给出一个中文句子，以及句中出现的一个数值（用 <NUM> 标注它在句中的位置）。
请回答：**这个数值描述的对象是什么**，也就是"什么的数值"。

严格约束：
1. 答案必须是**该句中出现过的连续片段**，一字不改。禁止概括、禁止造词。
2. **保留限定语**：若对象带限定成分，必须一并保留，不要退化成上位概念。
   例："双一流高校立项 7240 项" → 答 "双一流高校"，不要答 "立项"。
   例："人工智能领域项目 1420 项" → 答 "人工智能"，不要答 "项目"。
3. **计量单位不是对象**：工作日、小时、分钟、元、公里、个百分点、项、个 都是单位，
   不是被描述的对象。例："办结时限为 5 个工作日" → 答 "办结时限"，不要答 "工作日"。
4. **量词后跟的名词才是对象**：若数值后紧跟量词（件/人/户/座/辆/家/条/处/名/位/
   台/所/个 等）且量词后还有名词，被数的是那个名词。
   例："共评选出 380 件拟获奖作品" → 答 "拟获奖作品"，不要答 "本届中国新闻奖"。
5. **答案里不要包含数值本身**：答"国债发行规模"，不要答"第五期 155 亿元国债"。
6. 若句中该数值确实没有明确描述对象，回答 "未指明"。不要硬凑。
7. 若数值本身是主语（如"35% 的合同被退回"），回答 "未指明"。

输出严格的 JSON 数组，长度与输入一致，不要多余字段：
[{{"id": 1, "subject": "双一流高校"}}, {{"id": 2, "subject": "未指明"}}]

输入：
{items}
"""

_PROMPTS = {"v2": _USER_V2, "v4": _USER_V4}
# prompt 版本进缓存键：否则改了 prompt 仍会命中上一版的答案，A/B 完全失效。
# 默认 v2：留出集上 v2 命中 83/88、v4 命中 81/88（v4 多修的 1 条抵不过
# 工业产量公报上丢的 3 条）。v4 留作可切换的实验版。
_PROMPT_VER = os.environ.get("DOCVIZ_SUBJECT_PROMPT", "v2").strip() or "v2"
_USER = _PROMPTS.get(_PROMPT_VER, _USER_V2)

# 模型明确回答"未指明" → 空串（调用方采纳，覆盖规则结果）
# 模型没作答（缺 id / 空字段） → None（调用方保留规则结果）
_UNRESOLVED = {"", "未指明", "无", "none", "null", "n/a", "未知", "不明确"}
_CACHE_FILE = ".llm_subject_cache.json"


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


def _slot_key(model: str, sentence: str, raw: str) -> str:
    """缓存键必须带模型名与 prompt 版本。

    不带模型名时，换 chat 换 embedding 仍会命中上一轮 flash 的结果，
    "换更强模型再测一遍"这件事会静默失效；不带 prompt 版本时同理，
    A/B 两套 prompt 会共用一份答案，对比出来的差异全是假的 —— 两个都踩过。
    """
    raw_key = f"{model}\x00{_PROMPT_VER}\x00{sentence}\x00{raw}"
    return hashlib.md5(raw_key.encode("utf-8")).hexdigest()


def _norm_answer(raw: str | None) -> str | None:
    """把模型答案归一成三种语义。

    None  = 模型没作答（缺 id / 空字段）→ 调用方保留规则结果
    ""    = 模型明确说"未指明"      → 调用方采纳，主体置为未指明
    其他  = 采纳
    """
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if s.lower() in _UNRESOLVED:
        return ""
    return s


def _build_items(batch: list[tuple[str, str]]) -> str:
    out = []
    for i, (sent, raw) in enumerate(batch, 1):
        marked = sent.replace(raw, f"<NUM>{raw}</NUM>", 1)
        out.append(f"{i}. 句子：{marked}\n   数值：{raw}")
    return "\n".join(out)


def _endpoint(base_url: str) -> str:
    """兼容各家 base_url 形态：已带 /vN 的不再重复拼版本号。"""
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


def _call_once(items: str, cfg: Config) -> list[dict]:
    llm = cfg.llm
    payload = {
        "model": llm.model,
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": _USER.format(items=items)},
        ],
        "temperature": llm.subject_temperature,   # 归位要可复现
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
        return _parse_array(body["choices"][0]["message"]["content"])

    with httpx.Client(timeout=llm.timeout) as client:
        resp = client.post(url, json=payload, headers=headers)
        resp.raise_for_status()
        data = resp.json()
    return _parse_array(data["choices"][0]["message"]["content"])


def _call_with_retry(items: str, cfg: Config, tries: int = 3) -> list[dict]:
    last: Exception | None = None
    for i in range(tries):
        try:
            return _call_once(items, cfg)
        except Exception as exc:              # 网络抖动 / 限流：退避后重试
            last = exc
            if i + 1 < tries:
                time.sleep(1.5 * (i + 1))
    raise last if last else RuntimeError("调用失败")


def resolve_subjects(slots: list[tuple[str, str]], cfg: Config,
                     audit: dict | None = None) -> list[str | None]:
    """批量归位。

    slots：[(句子, 数值原文片段)]，数值原文用于在句中标记 <NUM>。
    返回与 slots 等长的列表，**三种值含义不同**：
      * `None` —— 模型没作答（未配置 / 超出成本上限 / 调用失败 / 缺 id）→ 保留规则结果
      * `""`   —— 模型明确回答"未指明" → 采纳，主体置为未指明
      * 非空串 —— 采纳
    早期版本把后两种都压成 `""`，调用方 `if not s: continue` 于是把"模型说未指明"
    也当成"没问到"，反而保留规则的垃圾主体（"震已造成"）——这是本模块最贵的 bug。
    任何异常都在这里被吞掉，主流程不受影响。

    audit：可选的计数器。调用方传一个空 dict 进来，这里把"到底发了几次请求、
    命中多少缓存、成功归位多少条、模型主动弃权多少条"写进去——用户点完开关要能
    看见实际发生了什么，而不是只能猜。
    """
    n = len(slots)
    if audit is not None:
        audit.update({"configured": bool(cfg is not None and cfg.llm.subject_ready),
                      "candidates": n, "requests": 0, "failed": 0,
                      "cache_hits": 0, "resolved": 0, "abstained": 0, "capped": 0,
                      "prompt": _PROMPT_VER,
                      "model": (cfg.llm.model if cfg is not None else "")})
    if n == 0 or cfg is None:
        return [None] * n
    llm = cfg.llm
    if not llm.subject_ready:
        return [None] * n

    cap = max(1, int(llm.subject_max_slots or 240))
    work = slots[:cap]
    batch = max(1, int(llm.subject_batch or 12))
    if audit is not None:
        audit["capped"] = len(work)

    model = str(llm.model or "")
    cache_path = _cache_path(cfg)
    cache = _load_cache(cache_path)
    out: list[str | None] = [None for _ in range(n)]

    todo: list[tuple[int, tuple[str, str]]] = []
    for idx, item in enumerate(work):
        k = _slot_key(model, *item)
        if k in cache:
            v = cache[k]
            out[idx] = None if v is None else str(v)
            if audit is not None and out[idx]:
                audit["cache_hits"] += 1
        else:
            todo.append((idx, item))

    for start in range(0, len(todo), batch):
        chunk = todo[start:start + batch]
        items = _build_items([it for _, it in chunk])
        try:
            if audit is not None:
                audit["requests"] += 1
            res = _call_with_retry(items, cfg)
        except Exception:
            # 增强项失败 = 保持规则结果，不重试到天荒地老
            if audit is not None:
                audit["failed"] += 1
            break
        by_id = {}
        for obj in res:
            if isinstance(obj, dict):
                try:
                    by_id[int(obj.get("id"))] = obj.get("subject")
                except (TypeError, ValueError):
                    continue
        for seq, (idx, item) in enumerate(chunk, 1):
            out[idx] = _norm_answer(by_id.get(seq))
            cache[_slot_key(model, *item)] = out[idx]
        _save_cache(cache_path, cache)        # 增量落盘，中断不丢已付费结果

    if audit is not None:
        tail = out[:len(work)]
        audit["resolved"] = sum(1 for s in tail if s)
        audit["abstained"] = sum(1 for s in tail if s == "")
    return out

