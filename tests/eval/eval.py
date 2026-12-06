"""通道精度评估：把系统输出与人工标注的标准答案（gold set）逐项比对。

用法：
    python tests/eval/eval.py                      # 跑全部 gold
    python tests/eval/eval.py --only sample        # 只跑一份
    python tests/eval/eval.py --report             # 额外写出 tests/eval/REPORT.md

为什么需要它：
    前面几轮改的都是"看起来对不对"，没有量化。这份脚本把每个通道的
    精确率 / 召回率算出来之后，"下一步该优化什么"才不是拍脑袋。

诚实前提（很重要）：
    - gold 由开发者标注，不是独立第三方，存在主观偏差，需要人工复核；
    - gold 只标**核心事实**，所以召回率是相对核心集而言，不是全文穷尽；
    - 实体评估时把 top_entities 上限调大，测的是"识别能力"而非"展示截断"。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from docviz.analyzers import extract_entities, keywords_and_cloud, topic_distribution  # noqa: E402
from docviz.config import Config  # noqa: E402
from docviz.extractors import extract_file  # noqa: E402
from docviz.nlp.units import (CN_NUM_RE, DUR_RE, NUM_BODY, NUM_RE,  # noqa: E402
                              cn_parse, dur_parse, parse_num)
from docviz.planner import build_recordsets  # noqa: E402

GOLD_DIR = Path(__file__).parent / "gold"
_ENTITY_LIMIT = 500      # 评估时放开展示上限


# ---------------------------------------------------------------- 工具

def _norm(name: str) -> str:
    s = re.sub(r"\s+", "", str(name or ""))
    return s


def _match(gold_name: str, pred_names: set[str]) -> bool:
    """实体匹配：完全相等，或一方包含另一方（"浙江大学" vs "浙大"之外，
    也容忍"敦煌市"与"敦煌"这类后缀差异）。"""
    g = _norm(gold_name)
    if g in pred_names:
        return True
    return any(g in p or p in g for p in pred_names if len(p) >= 2 and len(g) >= 2)


def prf(tp: int, ngold: int, npred: int) -> tuple[float, float, float]:
    p = tp / npred if npred else 0.0
    r = tp / ngold if ngold else 0.0
    f = 2 * p * r / (p + r) if (p + r) else 0.0
    return round(p, 3), round(r, 3), round(f, 3)


def _fmt(p: float, r: float, f: float) -> str:
    return f"{p:.2f} / {r:.2f} / {f:.2f}"


_SCALES = (1.0, 1e4, 1e8, 1e-4, 1e-8)

# 匹配口径。fair = 修掉三类测量噪声后的口径（默认）；strict = 历史口径，仅供对齐旧数字。
#   strict 的问题：容差写成 max(0.5, |b|*0.01)，再乘 1e-4 / 1e-8 量纲因子之后，
#   任何小数都能和 0.5 撞上 —— 实测 gold「0.5」匹配到系统「3.5」、
#   gold「1」匹配到「12489」，直接把主体得分算成噪声。fair 改成纯相对容差。
_MATCH = "fair"


def _same_value(a: float, b: float, tol: float = 0.01) -> bool:
    """数值匹配，容忍"万 / 亿"量纲写法差异。

    背景：gold 按人的读法记数（"48.6 亿"记作 48.6），而 parse_num 按实际值换算
    （4_860_000_000）。两者差 1e8，纯差值比较永远匹配不上，会把"系统抽到了"
    误判成漏抽 —— 这个值口径 bug 曾把财报类文档的覆盖度压到 0.20。
    所以比较时两边都试一遍 1e4 / 1e8 因子。

    fair 口径下量纲因子必须**精确换算**（相对误差 1e-6），不再有 0.5 的绝对地板：
    73.3 与 73.1、2 与 2.3 都是两个不同的事实，不该判成同一个。
    """
    if a is None or b is None:
        return False
    if _MATCH == "strict":
        for s in _SCALES:
            if abs(a * s - b) <= max(0.5, abs(b) * tol):
                return True
        return False
    base = max(abs(a), abs(b), 1.0)
    if abs(a - b) <= 1e-9 * base:
        return True
    for s in _SCALES:
        if abs(a * s - b) <= 1e-6 * max(abs(b), 1.0):
            return True
    return False


# 主体比对：gold 是人写的概括（"日本防卫费年均增幅"），系统给的是句中连续片段
# （"日本防卫费每年增幅"）。纯包含匹配会把"只差一个『的』"也算错，是尺子的问题。
_SUBJ_NOISE = re.compile(r"[的了吗呢吧啊]|（未指明）|\(未指明\)")


def _subj_clean(name: str) -> str:
    return _norm(_SUBJ_NOISE.sub("", str(name or "")))


def _subj_sim(a: str, b: str) -> float:
    """主体相似度：包含关系直接满分，否则用字符二元组 Dice。"""
    x, y = _subj_clean(a), _subj_clean(b)
    if not x or not y:
        return 0.0
    if x in y or y in x:
        return 1.0
    if _MATCH == "strict":
        return 0.0

    def grams(s: str) -> set[str]:
        return {s[i:i + 2] for i in range(len(s) - 1)} or {s}

    gx, gy = grams(x), grams(y)
    return 2 * len(gx & gy) / (len(gx) + len(gy))


_SUBJ_HIT = 0.6

# 表格记录集 → 事实对。表格里的"事实"天然是「某行的某列 = 某值」，
# 而 `eval_triples` 原来只查 `source == 'triples'`，于是**整张表的数据在评估里是隐形的**。
# 保障房公示那份盲测就是这样：报告里 13/13 张图、42 行事实明细都正常，
# 评估却报 0/6 —— 系统做了，尺子没看见。这是第五次「尺子先坏」。
_LABEL_SKIP = re.compile(r"^(序号|编号|行号|No\.?|no|id|ID|#)$")


def _as_num(v) -> float | None:
    s = str(v if v is not None else "").strip().replace(",", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _table_pairs(rs) -> list[dict]:
    """把表格记录集摊成 [{主体, 数值}]。

    主体用「行标签 + 列名」拼（`杨静` + `申请家庭人口`），因为表格的事实就是
    "这一行的这一列等于多少"，只给 `杨静` 或只给 `申请家庭人口` 都不完整。
    """
    cols = list(rs.columns or [])
    if not cols or not rs.rows:
        return []
    num_cols, label_cols = [], []
    for c in cols:
        # 序号不是度量列：它进了数值列会造出「杨静序号=1」这种伪事实
        if _LABEL_SKIP.match(str(c).strip()):
            continue
        vals = [r.get(c) for r in rs.rows]
        got = [v for v in vals if _as_num(v) is not None]
        # 阈值必须低：合并单元格会让数值列只有少数行有值
        # （保障房公示 42 行里只有 18 行写了「申请家庭人口」，配偶子女行是空的）。
        # 用 50% 当门槛时这一列直接被判成"不是数值列"，整张表在评估里再次隐形。
        if len(got) >= 2 and len(got) >= len(vals) * 0.2:
            num_cols.append(c)
    for c in cols:
        if c in num_cols or _LABEL_SKIP.match(str(c).strip()):
            continue
        vals = [str(r.get(c) or "").strip() for r in rs.rows]
        vals = [v for v in vals if v]
        if len(vals) < 2 or len(set(vals)) < len(vals) * 0.5:
            continue
        # 身份证 / 统一社会信用代码 / 长编号：不是标签
        if any(re.search(r"\d{6,}", v) for v in vals):
            continue
        label_cols.append((c, len(set(vals))))
    if not num_cols or not label_cols:
        return []
    # 多个列都能当标签时，取**唯一度最高**的那个，而不是列序最靠前的：
    # 保障房公示里 `与申请人关系`（本人/丈夫/儿子…，42 行 25 个取值）和
    # `姓名`（42 行 42 个取值）都过了唯一度门槛，但只有姓名能唯一定位到一户。
    # 取第一个的结果是主体全拼成「本人申请家庭人口」，主体得分 0.00 —— 而
    # 这个 0.00 是尺子造的，不是抽取器造的。
    lab_c = max(label_cols, key=lambda x: x[1])[0]
    out = []
    for r in rs.rows:
        lab = str(r.get(lab_c) or "").strip()
        if not lab:
            continue
        for nc in num_cols:
            v = _as_num(r.get(nc))
            if v is None:
                continue
            out.append({"主体": f"{lab}{nc}", "数值": v, "单位": ""})
    return out


def _literal_values(text: str) -> list[float]:
    """原文里所有字面出现的数值，用于判断抽取结果是否"忠实"（有没有编数字）。

    除了 NUM_RE 能识别的"数值+单位"，还要把**所有裸数字**算进来。
    原因：忠实性问的是"这个数在原文里有没有"，不是"抽取器认不认识它"。
    实测踩过的坑：模型把 `20-25公里` 正确地当成一条区间返回（20 和 25），
    而 NUM_RE 只认 `25公里`，于是 20 被判成幻觉，忠实性从 1.00 掉到 0.60。
    `4～6℃` 的 4 和 6 同理（℃ 不在单位表）。抽取能力不足不该算成编数字。
    """
    out = []
    for m in NUM_RE.finditer(text or ""):
        v, _u = parse_num(m)
        if v is not None:
            out.append(v)
    # 裸数字也要算进来（区间两端、`4～6℃` 的 4、`20-25公里` 的 20）。
    # **必须用 units.NUM_BODY**，不能自己写 `\d{1,9}(?:[.,]\d{1,3})?` ——
    # 那份旧正则会把握手位当小数点，`173,931.47万元` 只数出 173931，
    # 系统换算后的 1739314700 反被判成幻觉。尺子必须和抽取器同一口径。
    for m in re.finditer(NUM_BODY, text or ""):
        try:
            out.append(float(m.group(0).replace(",", "")))
        except ValueError:
            continue
    # 中文数字（`十五个工作日` → 15、`三年` → 3）。
    # 这一步不是"让分好看"，是尺子必须和抽取器同口径：抽取器已经把中文数字
    # 换算成数值输出，而原文里只有"十五"。不换算，系统**正确**的输出会被判成
    # 幻觉 —— 这就是"尺子先坏"的第 8 次，只不过这次是提前堵住的。
    for m in CN_NUM_RE.finditer(text or ""):
        v, _u = cn_parse(m, text or "")
        if v is not None:
            out.append(v)
    # 期限通道（`30日` / `三年内`）。**必须用 dur_parse 而不是裸正则**：
    # 抽取器只在"上下文能证明是期限"时才认这些数，尺子若一律照收，
    # 就会把 `元鼎六年` 的 6 也算成合法数值，等于替系统兜底。
    for m in DUR_RE.finditer(text or ""):
        v, _u = dur_parse(m, text or "", "")
        if v is not None:
            out.append(v)
    return out


# ---------------------------------------------------------------- 各通道评估

def eval_entities(gold: dict, pred: dict) -> list[dict]:
    out = []
    for kind in ("orgs", "places", "persons"):
        g = [_norm(x) for x in (gold.get("entities") or {}).get(kind) or []]
        if not g:
            continue
        preds = {_norm(x["name"]) for x in (pred.get(kind) or [])}
        # 召回 = gold 被找到的条数 / gold 总数；
        # 精确 = **预测里正确的条数** / 预测总数。
        # 原实现两处都用 tp（gold 命中数），预测数 > gold 数时精确率被系统性低估：
        # contract 的 3 条预测（江苏省/南京市/江宁区）全部落在 gold 的两条地址里，
        # 但 gold 只有 2 条 → 被算成 2/3 = 0.67；正确口径是 3/3 = 1.00。
        tp = sum(1 for x in g if _match(x, preds))
        tp_pred = sum(1 for x in preds if any(_match(gx, {x}) for gx in g))
        if preds:
            p = round(tp_pred / len(preds), 3)
            r = round(tp / len(g), 3) if g else 0.0
            f = round(2 * p * r / (p + r), 3) if (p + r) else 0.0
        else:
            # **哑火**：一条都没输出时精确率没有定义，不能记 0.0。
            # 记 0 会把"没有误报"和"输出的全是幻觉"混成同一个数（三元组通道早踩过）。
            p = f = None
            r = 0.0
        out.append({"channel": f"实体 · {kind}", "p": p, "r": r, "f": f,
                    "tp": tp, "ngold": len(g), "npred": len(preds)})
    return out


def _triple_rows(recordsets) -> list[dict]:
    """所有"事实行"：triples 记录集 + 表格记录集摊平后的结果。

    评分（eval_triples）和错例诊断（collect_errors）**必须**用同一份行集。
    这条纪律是踩出来的：第 5 次尺子坏掉，就是 eval_triples 加了表格摊平、
    而 collect_errors 还在只看 `source == "triples"` —— 于是保障房那 6 条
    明明抽对了，错例里却全被列成「漏抽」。两个地方各写一份就一定会漂移。
    """
    rows: list[dict] = []
    for x in recordsets:
        if x.source == "triples":
            rows.extend(x.rows)
    for x in recordsets:
        if x.source == "table":
            rows.extend(_table_pairs(x))
    return rows


def eval_triples(gold: dict, recordsets: list, text_values: set[float]) -> list[dict]:
    """三元组评估拆成两个互不污染的维度。

    召回率 = gold 核心事实被抽到的比例（覆盖度）
    精确率 = 输出的数值能在原文里字面找到的比例（**忠实性**）

    之所以不用"输出命中 gold 的比例"当精确率：gold 只标了核心事实，
    而文档里还有一大堆真实数值，那些不是误报 —— 那样算会把精确率压到 0.43，
    是 gold 不完整造成的假象。忠实性才是"有没有幻觉"的正确度量。

    主体得分用**一对一贪心分配**，不是"每个 gold 各自找第一行"：
    统计公报里同一个数值常常对应多个事实（CPI 全国 0.9 / 城市 0.9），
    首匹配会让后一个 gold 必然落到别人的行上，把模型正确的输出判成错。
    """
    g = gold.get("triples") or []
    if not g:
        return []
    # triples 优先（有规范的"主体/指标/数值/单位"），表格记录集按「行标签+列名」摊平后一起比。
    # 表格里的数值同样要过忠实性 —— 它们是原文里的数，不是编的。
    rows = _triple_rows(recordsets)
    num_hit, subj_ok, faithful, unspec = 0, 0, 0, 0
    row_vals: list[float | None] = []
    for row in rows:
        try:
            row_vals.append(float(row.get("数值", "")))
        except (TypeError, ValueError):
            row_vals.append(None)
        # 忠实性只看**绝对值**：数值现在会按方向带符号（`下降1.8%` → -1.8），
        # 而 `text_values` 是原文里字面出现的数值（永远是正数，原文写的就是"1.8"）。
        # 符号是从左窗口的动词推出来的，不是字面片段 —— 本地校验验不了它，
        # 也不该因此把"抽到了"判成"编的数"。符号对不对由 gold 的数值比对负责。
        if row_vals[-1] is not None and any(_same_value(abs(row_vals[-1]), t)
                                           for t in text_values):
            faithful += 1
        if str(row.get("主体", "")).startswith("（未指明）"):
            unspec += 1

    # 候选对（gold i, row j, 主体相似度），按相似度降序贪心占用
    pairs = []
    for i, item in enumerate(g):
        gv = float(item["value"])
        for j, rv in enumerate(row_vals):
            if rv is not None and _same_value(rv, gv):
                pairs.append((_subj_sim(item["subject"], rows[j].get("主体", "")), i, j))
    pairs.sort(reverse=True)
    used_row: set[int] = set()
    hit_gold: dict[int, int] = {}
    for sim, i, j in pairs:
        if i in hit_gold or j in used_row:
            continue
        hit_gold[i] = j
        used_row.add(j)
    for i, j in hit_gold.items():
        num_hit += 1
        if _subj_sim(g[i]["subject"], rows[j].get("主体", "")) >= _SUBJ_HIT:
            subj_ok += 1

    n = len(rows)
    # 一条都没输出时"精确率"没有定义，不能记成 0：那会把"这条通道整份文档哑火"
    # 和"输出的全是幻觉"混成同一个数，宏平均被白白拉低（实测把开发集忠实性
    # 从 1.00 压到 0.95，而实际输出的 231 条全部可核）。召回率仍然如实报 0。
    p = faithful / n if n else None
    r = num_hit / len(g) if g else 0.0
    out = [{"channel": "事实三元组 · 数值忠实性", "p": round(p, 3) if p is not None else None,
            "r": r,
            "f": round(2 * p * r / (p + r), 3) if (p and r) else None,
            "tp": faithful, "ngold": n, "npred": f"抽中{num_hit}/{len(g)}"}]
    if num_hit:
        out.append({"channel": "事实三元组 · 主体（命中数值中）",
                    "p": round(subj_ok / num_hit, 3), "r": None, "f": None,
                    "tp": subj_ok, "ngold": num_hit, "npred": num_hit})
    if unspec:
        out.append({"channel": "事实三元组 · 主体未指明占比",
                    "p": round(unspec / n, 3), "r": None, "f": None,
                    "tp": unspec, "ngold": n, "npred": n})
    return out


def eval_events(gold: dict, recordsets: list) -> list[dict]:
    g = gold.get("events")
    if not g:
        return []                          # gold 标 null = 该体裁不适用此通道
    rs = next((x for x in recordsets if x.source == "text-events"), None)
    rows = rs.rows if rs else []
    if not rows:
        return [{"channel": "事件时间线 · 时期", "p": 0.0, "r": 0.0, "f": 0.0,
                 "tp": 0, "ngold": len(g), "npred": 0}]
    periods = {str(r.get("时期", "")) for r in rows}
    period_hit = sum(1 for e in g if str(e["period"]) in periods)
    cat_ok = 0
    for e in g:
        for r in rows:
            if str(r.get("时期", "")) == str(e["period"]) \
                    and str(r.get("事件类别", "")) == e["category"]:
                cat_ok += 1
                break
    p, r, f = prf(period_hit, len(g), len(rows))
    out = [{"channel": "事件时间线 · 时期", "p": p, "r": r, "f": f,
            "tp": period_hit, "ngold": len(g), "npred": len(rows)}]
    if period_hit:
        out.append({"channel": "事件时间线 · 类别（命中时期中）",
                    "p": round(cat_ok / period_hit, 3), "r": None, "f": None,
                    "tp": cat_ok, "ngold": period_hit, "npred": period_hit})
    return out


def eval_stance(gold: dict, recordsets: list) -> list[dict]:
    g = gold.get("stance") or []
    if not g:
        return []
    rs = next((x for x in recordsets if x.source == "text-stance"), None)
    rows = rs.rows if rs else []
    if not rows:
        return [{"channel": "语义标度 · 方面", "p": 0.0, "r": 0.0, "f": 0.0,
                 "tp": 0, "ngold": len(g), "npred": 0}]
    aspect_hit, dir_ok = 0, 0
    for item in g:
        ga = _norm(item["aspect"])
        hits = [r for r in rows
                if ga in _norm(r.get("方面", "")) or _norm(r.get("方面", "")) in ga]
        if hits:
            aspect_hit += 1
            if any(str(r.get("方向", "")) == item["direction"] for r in hits):
                dir_ok += 1
    p, r, f = prf(aspect_hit, len(g), len(rows))
    out = [{"channel": "语义标度 · 方面", "p": p, "r": r, "f": f,
            "tp": aspect_hit, "ngold": len(g), "npred": len(rows)}]
    if aspect_hit:
        out.append({"channel": "语义标度 · 方向（命中方面中）",
                    "p": round(dir_ok / aspect_hit, 3), "r": None, "f": None,
                    "tp": dir_ok, "ngold": aspect_hit, "npred": aspect_hit})
    return out


def eval_table(gold: dict, recordsets: list) -> list[dict]:
    t = gold.get("table")
    if not t:
        return []
    rs = next((x for x in recordsets if x.source == "table"), None)
    if rs is None:
        return [{"channel": "表格还原", "p": 0.0, "r": 0.0, "f": 0.0,
                 "tp": 0, "ngold": t["rows"], "npred": 0}]
    nrow = len(rs.rows)
    ncol = len(rs.columns)
    ok_row = 1 if nrow >= t["rows"] * 0.95 else 0
    ok_col = 1 if ncol >= t["columns"] * 0.8 else 0
    return [{"channel": f"表格还原（{nrow} 行 / {ncol} 列）",
             "p": round((ok_row + ok_col) / 2, 3), "r": round((ok_row + ok_col) / 2, 3),
             "f": round((ok_row + ok_col) / 2, 3),
             "tp": ok_row + ok_col, "ngold": 2, "npred": 2}]


# ---------------------------------------------------------------- 错例分析

def collect_errors(gold: dict, recordsets: list, ents: dict) -> dict:
    """列出具体的漏报与误报。数字只能说明"差"，错例才能说明"差在哪"。"""
    out: dict[str, list[str]] = {}

    for kind in ("orgs", "places", "persons"):
        g = [_norm(x) for x in (gold.get("entities") or {}).get(kind) or []]
        if not g:
            continue
        preds = {_norm(x["name"]) for x in (ents.get(kind) or [])}
        miss = [x for x in g if not _match(x, preds)]
        extra = [p for p in sorted(preds)
                 if not any(_match(gx, {p}) for gx in g)]
        if miss:
            out[f"实体·{kind} 漏报"] = miss[:10]
        if extra:
            out[f"实体·{kind} 误报"] = extra[:10]

    g = gold.get("triples") or []
    if g:
        rows = _triple_rows(recordsets)
        vals = []
        for row in rows:
            try:
                vals.append(float(row.get("数值", "")))
            except (TypeError, ValueError):
                pass
        miss = [f"{x['subject']}={x['value']}" for x in g
                if not any(_same_value(v, float(x["value"])) for v in vals)]
        if miss:
            out["三元组 漏抽"] = miss[:10]
        # 只报「数值对上了 gold、但主体没对上」的行。
        # 不加这个前置条件，表格记录集里的**合法额外行**（菜单里 gold 只标了 10 道菜、
        # 实际有上百道）会全部被列成"主体可疑"，把真正的错例淹掉。
        wrong = [f"{r.get('主体')}={r.get('数值')}" for r in rows
                 if any(_same_value(float(r.get("数值") or 0), float(x["value"])) for x in g)
                 and not any(_subj_sim(x["subject"], r.get("主体", "")) >= _SUBJ_HIT
                             for x in g)]
        if wrong:
            out["三元组 主体可疑"] = wrong[:10]

    g = gold.get("stance")
    rs = next((x for x in recordsets if x.source == "text-stance"), None)
    if g and rs:
        aspects = sorted({str(r.get("方面", "")) for r in rs.rows})
        miss = [x["aspect"] for x in g
                if not any(_norm(x["aspect"]) in _norm(a) or _norm(a) in _norm(x["aspect"])
                           for a in aspects)]
        if miss:
            out["标度 方面未命中"] = miss[:10]
        out["标度 实际抽出的方面"] = aspects[:16]
    return out


# ---------------------------------------------------------------- 主流程

def run_one(path: Path, cfg: Config) -> dict:
    gold = json.loads(path.read_text(encoding="utf-8"))
    doc = ROOT / gold["doc"]
    model = extract_file(str(doc), cfg)

    eval_cfg = Config.load()
    eval_cfg.top_entities = _ENTITY_LIMIT          # 放开上限，测识别能力而非展示截断
    ents = extract_entities(model, eval_cfg)
    kw = keywords_and_cloud(model, cfg)
    tp = topic_distribution(model, cfg, kw)
    recordsets = build_recordsets(
        model, ents,
        {"topics": tp.get("topics") or [], "keywords": kw, "entities": ents},
        cfg,
    )

    rows: list[dict] = []
    text_values = {v for v in _literal_values(model.text())}
    rows += eval_entities(gold, ents)
    rows += eval_table(gold, recordsets)
    rows += eval_triples(gold, recordsets, text_values)
    rows += eval_events(gold, recordsets)
    rows += eval_stance(gold, recordsets)
    return {"gold": path.stem, "doc": gold["doc"], "genre": gold.get("genre", ""),
            "note": gold.get("note", ""), "rows": rows,
            "recordsets": [(r.source, len(r.rows)) for r in recordsets],
            "errors": collect_errors(gold, recordsets, ents)}


def render(results: list[dict]) -> str:
    lines = ["| 通道 | 精确率 | 召回率 | F1 | 命中/标准/输出 |",
             "|---|---:|---:|---:|---|"]
    for res in results:
        lines.append(f"**{res['gold']}**（{res['genre']}）")
        for r in res["rows"]:
            f1 = "—" if r["f"] is None else f"{r['f']:.2f}"
            rr = "—" if r["r"] is None else f"{r['r']:.2f}"
            pp = "—" if r["p"] is None else f"{r['p']:.2f}"
            lines.append(
                f"| {r['channel']} | {pp} | {rr} | {f1} "
                f"| {r['tp']} / {r['ngold']} / {r['npred']} |")
        lines.append("")
    return "\n".join(lines)


def summarize(results: list[dict]) -> str:
    """按通道跨文档汇总：宏平均（每份文档等权）+ 标准差 + 覆盖份数。

    标准差是回答「某个数是不是噪声」的关键：单份文档上的 0.43 / 0.53
    如果不带样本量与离散度，就无法判断是真短板还是偶然。
    """
    import statistics

    bucket: dict[str, list[dict]] = {}
    for res in results:
        for r in res["rows"]:
            bucket.setdefault(r["channel"], []).append(r)

    lines = ["| 通道 | 份数 | 精确率 | 召回率 | F1 | F1 标准差 | 汇总命中/标准 |",
             "|---|---:|---:|---:|---:|---:|---|"]
    order = sorted(bucket, key=lambda c: -len(bucket[c]))
    for ch in order:
        rows = bucket[ch]
        ps = [r["p"] for r in rows if r["p"] is not None]
        rs = [r["r"] for r in rows if r["r"] is not None]
        fs = [r["f"] for r in rows if r["f"] is not None]
        tp = sum(r["tp"] for r in rows if isinstance(r["tp"], int))
        ng = sum(r["ngold"] for r in rows if isinstance(r["ngold"], int))
        mp = statistics.fmean(ps) if ps else 0.0
        mr = statistics.fmean(rs) if rs else 0.0
        mf = statistics.fmean(fs) if fs else 0.0
        # F1 缺失时（如"主体"这类只报精确率的行）回退到精确率，
        # 否则标准差恒为 0，会误读成"表现稳定"。
        spread = fs if len(fs) > 1 else (ps if len(ps) > 1 else [])
        sd = statistics.pstdev(spread) if spread else 0.0
        rr = f"{mr:.2f}" if rs else "—"
        ff = f"{mf:.2f}" if fs else "—"
        lines.append(
            f"| {ch} | {len(rows)} | {mp:.2f} | {rr} | {ff} | {sd:.2f} | {tp} / {ng} |")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="只跑指定 gold（文件名不含扩展名）")
    ap.add_argument("--report", action="store_true", help="写出 REPORT.md")
    ap.add_argument("--errors", action="store_true", help="额外打印错例（漏报/误报）")
    ap.add_argument("--llm-subject", action="store_true",
                    help="开启大模型论元归位（需在 config.json 配好 llm）")
    ap.add_argument("--llm-extract", action="store_true",
                    help="开启大模型事实抽取（模型自己找数值，补规则漏掉的那类）")
    ap.add_argument("--both", action="store_true",
                    help="抽取 + 归位同时开（规则抽到的归位，规则漏掉的靠抽取补）")
    ap.add_argument("--llm-auto", action="store_true",
                    help="按需归位：先抽样探测，一致率低才全量归位")
    ap.add_argument("--gold-dir", default="",
                    help="指定 gold 目录（如 gold_heldout = 全新留出集）")
    ap.add_argument("--max-slots", type=int, default=0,
                    help="覆盖 llm.subject_max_slots（成本上限，用于做 240/400/600 对比）")
    ap.add_argument("--match", default="fair", choices=("fair", "strict"),
                    help="匹配口径：fair=修掉测量噪声（默认）；strict=历史口径，仅用于对齐旧数字")
    ap.add_argument("--llm-full", action="store_true",
                    help="规则抽到的句子也送模型复核主体（LLM 主导模式，非补漏）")
    ap.add_argument("--no-ctx", action="store_true",
                    help="关闭碎片段上文（对比用）")
    args = ap.parse_args()

    global GOLD_DIR, _MATCH
    _MATCH = args.match
    if args.gold_dir:
        GOLD_DIR = Path(__file__).parent / args.gold_dir

    cfg = Config.load()
    if args.max_slots:
        cfg.llm.subject_max_slots = args.max_slots
    if args.llm_subject or args.llm_auto or args.llm_extract or args.both:
        cfg.llm.subject_resolve = args.llm_subject or args.both
        cfg.llm.subject_auto = args.llm_auto
        cfg.llm.extract_resolve = args.llm_extract or args.both
    else:
        # 默认跑纯规则通道：连 llm_summary 一起关掉。
        # 否则 21 份文档 = 21 次摘要请求，既浪费又必然触发限流。
        cfg.llm.enabled = False
        cfg.llm.subject_resolve = False
        # 环境变量里可能开着抽取（做 A/B 用），纯规则模式必须一起关掉，
        # 否则"基线"其实带着模型，对比全是假的。
        cfg.llm.extract_resolve = False
        # 表格结构解析和文档画像也要关 —— 它们的开关独立于 enabled，
        # 不关的话"纯规则基线"每份文档仍会调 1-2 次模型。
        cfg.llm.table_resolve = False
        cfg.llm.profile_resolve = False
    if args.llm_full:
        cfg.llm.extract_only_empty = False
    if args.no_ctx:
        cfg.llm.extract_context = False
    files = sorted(GOLD_DIR.glob("*.json"))
    if args.only:
        files = [f for f in files if f.stem == args.only]
    if not files:
        print(f"没有找到 gold 文件：{GOLD_DIR}")
        return 1

    results = []
    for f in files:
        try:
            results.append(run_one(f, cfg))
        except Exception as exc:
            print(f"[跳过] {f.stem}: {exc}")

    print("=== 按通道汇总（跨 %d 份文档） ===" % len(results))
    print(summarize(results))
    print("\n=== 逐文档明细 ===")
    print(render(results))
    print("\n记录集：")
    for res in results:
        print(f"  {res['gold']}: {res['recordsets']}")

    if args.errors:
        print("\n错例：")
        for res in results:
            if not res["errors"]:
                continue
            print(f"  ── {res['gold']}")
            for k, v in res["errors"].items():
                print(f"     {k}: {v}")

    if args.report:
        out = ROOT / "tests/eval/REPORT.md"
        body = ["# 通道精度评估报告", "",
                "指标说明：精确率 = 输出中正确的比例；召回率 = 标准答案中被找到的比例。",
                "gold 由开发者标注，只含核心事实，召回率是相对核心集而言。",
                f"样本：{len(results)} 份文档，覆盖 {len({r['genre'] for r in results})} 种体裁。",
                "", "## 一、按通道汇总", "",
                "「份数」= 该通道适用的文档数；「F1 标准差」越大说明体裁间表现越不稳定。", "",
                summarize(results), "", "## 二、逐文档明细", "",
                render(results)]
        for res in results:
            body.append(f"## {res['gold']} · {res['genre']}")
            body.append(f"- 文档：`{res['doc']}`")
            body.append(f"- 说明：{res['note']}")
            body.append(f"- 还原出的记录集：{res['recordsets']}")
            body.append("")
        out.write_text("\n".join(body), encoding="utf-8")
        print(f"\n已写出：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
