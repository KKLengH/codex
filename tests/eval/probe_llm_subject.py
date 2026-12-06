"""论元归位探针：只让 LLM 回答"这个数值在说谁"，其余环节一律不动。

设计意图
--------
21 份 gold 跑完后的结论是：数值定位健康（忠实性 0.95、方向 0.88），
崩的是论元归位（三元组主体 0.29、标度方面 0.08）。
所以本脚本**不碰主流程**，只做一件事：把"数值 → 主体"这一步换成 LLM，
用同一套 gold、同一套匹配口径打分，得到可对比的数字。

为什么是探针而不是直接改主流程：
- 零风险（不动任何生产代码）；
- 直接回答"LLM 到底能把 0.29 提到多少"——这个数决定项目长期路线；
- 规则侧的收益可预估（约 0.29→0.45，仅清洗碎片），LLM 的收益未知，先测未知的那半。

用法
----
    python tests/eval/probe_llm_subject.py --dry-run        # 不调 LLM，只验证流程与样本量
    python tests/eval/probe_llm_subject.py                  # 真跑（需要配置 LLM）
    python tests/eval/probe_llm_subject.py --only contract  # 只跑一份
    python tests/eval/probe_llm_subject.py --limit 40       # 限制请求条数，控成本

凭据：复用项目既有的 LLMConfig（config.json 的 llm 段，或环境变量
DOCVIZ_LLM_ENABLED=1 / DOCVIZ_LLM_BASE_URL / DOCVIZ_LLM_API_KEY / DOCVIZ_LLM_MODEL）。
未配置时脚本会说明原因并退出，不会静默产出假数字。
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from docviz.config import Config  # noqa: E402
from docviz.nlp.segment import split_sentences  # noqa: E402
from docviz.nlp.units import NUM_RE, parse_num  # noqa: E402
from eval import _same_value  # 数值口径必须与评估脚本一致（万/亿量纲归一）

HERE = Path(__file__).parent
GOLD_DIR = HERE / "gold"
CACHE = HERE / ".llm_subject_cache.json"

BATCH = 12  # 每次请求携带的数值个数


# ---------------------------------------------------------------- 匹配口径（与 eval.py 一致）

def _norm(name: str) -> str:
    return re.sub(r"\s+", "", str(name or ""))


def _match(gold_name: str, pred: str) -> bool:
    """完全相等，或一方包含另一方（容忍"敦煌市"/"敦煌"这类后缀差异）。"""
    g, p = _norm(gold_name), _norm(pred)
    if not g or not p or p == "未指明":
        return False
    if g == p:
        return True
    return (g in p or p in g) and len(g) >= 2 and len(p) >= 2


# ---------------------------------------------------------------- 采样：句 → 数值

def collect_slots(text: str) -> list[dict]:
    """把文档拆成「句子 + 句中的数值」槽位，供 LLM 归位。"""
    slots: list[dict] = []
    seen: set[tuple[str, float]] = set()
    for sent in split_sentences(text):
        if len(sent) < 6:
            continue
        for m in NUM_RE.finditer(sent):
            val, _unit = parse_num(m)      # 第二个返回值是单位，不是原文片段
            if val is None:
                continue
            key = (sent, val)
            if key in seen:
                continue
            seen.add(key)
            # raw 用完整匹配（如"480 万元"），标记 <NUM> 时才落在正确位置
            slots.append({"sentence": sent, "value": val, "raw": m.group(0)})
    return slots


# ---------------------------------------------------------------- 提示词

_SYSTEM = "你是严谨的中文信息抽取助手，只输出 JSON，不输出任何解释。"

_USER_V1 = """下面每条给出一个中文句子，以及句中出现的一个数值（用 <NUM> 标注它在句中的位置）。
请回答：**这个数值描述的对象是什么**，也就是"什么的{raw}"。

严格约束：
1. 答案必须是**该句中出现过的连续片段**，一字不改。禁止概括、禁止造词、禁止翻译。
2. 只回答被描述的对象本身，去掉量纲与单位（如"万元""公里""分钟"）、去掉时间限定（如"去年"）、去掉方位修饰（如"全省"）。
3. 若句中该数值确实没有明确描述对象，回答 "未指明"。不要硬凑。
4. 若数值本身就是主语（如"35% 的合同被退回"），回答 "未指明"。

输出严格的 JSON 数组，长度与输入一致，不要多余字段：
[{{"id": 1, "subject": "合同总价"}}, {{"id": 2, "subject": "未指明"}}]

输入：
{items}
"""

# v2 针对 v1 暴露出的两类错误加了约束：
#   (a) 保留限定语 —— v1 倾向退化为上位概念（"双一流高校立项 7240 项" 答成 "立项"）
#   (b) 单位不是对象 —— v1 把"5 个工作日"答成"工作日"，而对象是"办结时限"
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

PROMPTS = {"v1": _USER_V1, "v2": _USER_V2}


def build_items(slots: list[dict]) -> str:
    out = []
    for i, s in enumerate(slots, 1):
        marked = s["sentence"].replace(s["raw"], f"<NUM>{s['raw']}</NUM>", 1)
        out.append(f'{i}. 句子：{marked}\n   数值：{s["raw"]}')
    return "\n".join(out)


# ---------------------------------------------------------------- 调用

def call_llm(items: str, cfg, tpl: str = _USER_V2) -> list[dict]:
    payload = {
        "model": cfg.model,
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": tpl.format(items=items, raw="数值")},
        ],
        "temperature": 0,          # 归位任务要可复现，不要创造性
    }
    # 各家给的 base_url 形态不一：有的带 /v1（DeepSeek、百炼兼容模式），
    # 有的是 /v4、/v3（智谱、火山）。已带版本号的直接补 /chat/completions，
    # 没带的才补 /v1 —— 这样从控制台复制哪种都能直接用。
    base = cfg.base_url.rstrip("/")
    url = base + ("/chat/completions" if re.search(r"/v\d+$", base)
                  else "/v1/chat/completions")
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {cfg.api_key}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=cfg.timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    content = body["choices"][0]["message"]["content"]
    m = re.search(r"\[.*\]", content, re.S)
    if not m:
        raise ValueError(f"模型未返回 JSON 数组：{content[:200]}")
    return json.loads(m.group(0))


def load_cache() -> dict:
    if CACHE.exists():
        return json.loads(CACHE.read_text(encoding="utf-8"))
    return {}


# ---------------------------------------------------------------- 评分

def score(gold: dict, slots: list[dict]) -> dict:
    """对每个 gold 三元组，按 value 找候选槽位，比较主体是否命中。"""
    g = gold.get("triples") or []
    if not g:
        return {"ngold": 0, "hit": 0, "subj_ok": 0, "detail": []}
    hit = subj_ok = 0
    detail = []
    for t in g:
        v = float(t["value"])
        cands = [s.get("subject", "") for s in slots if _same_value(s["value"], v)]
        if cands:
            hit += 1
            ok = any(_match(t["subject"], c) for c in cands)
            subj_ok += 1 if ok else 0
            detail.append({"gold": t["subject"], "value": t["value"],
                           "pred": cands, "ok": ok})
        else:
            detail.append({"gold": t["subject"], "value": t["value"],
                           "pred": [], "ok": False})
    return {"ngold": len(g), "hit": hit, "subj_ok": subj_ok, "detail": detail}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--limit", type=int, default=0, help="限制请求次数，0=不限")
    ap.add_argument("--dry-run", action="store_true", help="不调 LLM，只验证流程与样本量")
    ap.add_argument("--prompt", default="v2", choices=sorted(PROMPTS),
                    help="提示词版本，v1=初版，v2=加限定语与单位约束（默认）")
    args = ap.parse_args()

    # 不同 prompt 版本用不同缓存文件，避免拿 v1 的结果当 v2 的分数
    global CACHE
    CACHE = HERE / (".llm_subject_cache.json" if args.prompt == "v1"
                    else f".llm_subject_cache_{args.prompt}.json")
    tpl = PROMPTS[args.prompt]

    cfg = Config.load()
    llm = cfg.llm

    if not args.dry_run:
        if not llm.enabled:
            print("未启用 LLM：请在 config.json 的 llm 段设置 enabled=true，"
                  "或设置环境变量 DOCVIZ_LLM_ENABLED=1")
            return 1
        if not llm.ready:
            print("LLM 配置不完整：需要同时提供 base_url、api_key、model")
            return 1

    files = sorted(GOLD_DIR.glob("*.json"))
    if args.only:
        files = [f for f in files if f.stem == args.only]
    if not files:
        print(f"没有找到 gold 文件：{GOLD_DIR}")
        return 1

    cache = load_cache()
    nreq = 0
    rows = []

    for f in files:
        gold = json.loads(f.read_text(encoding="utf-8"))
        text = (ROOT / gold["doc"]).read_text(encoding="utf-8")
        slots = collect_slots(text)
        if not slots:
            continue

        if args.dry_run:
            rows.append((f.stem, len(slots), None))
            continue

        for i in range(0, len(slots), BATCH):
            chunk = slots[i:i + BATCH]
            ckey = f"{f.stem}:{i}"
            if ckey in cache:
                for s, subj in zip(chunk, cache[ckey]):
                    s["subject"] = subj
                continue
            if args.limit and nreq >= args.limit:
                break
            res = None
            for attempt in range(3):        # 长句子批次偶发超时，重试而不是整轮失败
                try:
                    res = call_llm(build_items(chunk), llm, tpl)
                    break
                except Exception as exc:
                    if attempt == 2:
                        raise
                    print(f"    [重试 {attempt + 1}/2] {type(exc).__name__}")
                    time.sleep(4 * (attempt + 1))
            mapping = {int(r.get("id", 0)): str(r.get("subject", "")) for r in res}
            subs = [mapping.get(j + 1, "") for j in range(len(chunk))]
            cache[ckey] = subs
            for s, subj in zip(chunk, subs):
                s["subject"] = subj
            nreq += 1
            # 增量落盘：请求是花钱的，中途任何异常都不能让已完成的调用白跑
            CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=2),
                             encoding="utf-8")

        sc = score(gold, slots)
        rows.append((f.stem, len(slots), sc))

    if args.dry_run:
        total = sum(n for _, n, _ in rows)
        print(f"dry-run：{len(rows)} 份文档，共 {total} 个数值槽位，"
              f"预计 {sum(1 for _ in range(0, total, BATCH))} 次请求（batch={BATCH}）")
        for name, n, _ in rows:
            print(f"  {name}: {n}")
        print("\n流程可用。配置好 LLM 凭据后去掉 --dry-run 即可真跑。")
        return 0

    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")

    tg = th = ts = 0
    print("| 文档 | 数值槽位 | gold 数 | 数值命中 | 主体命中 | 主体准确率 |")
    print("|---|---:|---:|---:|---:|---:|")
    for name, nslots, sc in rows:
        if sc is None:
            continue
        tg += sc["ngold"]
        th += sc["hit"]
        ts += sc["subj_ok"]
        acc = f"{sc['subj_ok'] / sc['hit']:.2f}" if sc["hit"] else "—"
        print(f"| {name} | {nslots} | {sc['ngold']} | {sc['hit']} | {sc['subj_ok']} | {acc} |")
    print()
    print(f"gold 总数 {tg}，数值命中 {th}，主体命中 {ts}")
    print(f"覆盖度（数值召回）   : {th / tg:.2f}" if tg else "")
    print(f"主体准确率（命中中） : {ts / th:.2f}" if th else "无命中")
    print(f"端到端（占 gold 全集）: {ts / tg:.2f}" if tg else "")
    # 规则基线是宏平均（每份文档等权），所以这里必须同样用宏平均才可比；
    # 汇总平均会被大文档主导，跟 0.31 那个数不是一回事。
    accs = [sc["subj_ok"] / sc["hit"] for _, _, sc in rows if sc and sc["hit"]]
    if accs:
        macro = statistics.fmean(accs)
        sd = statistics.pstdev(accs) if len(accs) > 1 else 0.0
        print(f"主体准确率 宏平均（与规则同口径）: {macro:.2f}   离散度 {sd:.2f}   "
              f"覆盖 {len(accs)} 份")
    print(f"\n规则基线对照：主体准确率 0.31 宏平均（19 份）")
    print(f"实际请求次数 {nreq}，缓存已写入 {CACHE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
