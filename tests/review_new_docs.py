"""未见文档审阅台：批量跑文档，把"需要人看一眼"的地方列出来。

为什么需要它：本项目的真问题大多**不是分数掉出来的**，而是读输出读出来的
（一份统计公报 20 条机构预测里 18 条是描述性类别、`强台风` 被当人名、
`45 米/秒` 记成「长度(米)」—— 这些文档没有 gold，指标永远是 1.00）。

这个脚本把"读输出"变成一张表：
  * 可疑实体：不像人名的 nr 词、带描述性标记的机构、超长地名；
  * 可疑事实：未指明主体、主体含数字/以谓语收尾、原句有复合单位但指标没有、重复事实；
  * 图与结论：这次出了哪些图、结论句是什么（判断有没有"伪图表"）。

**它不是判据，是提示。** 标出来的不一定错，没标出来的也可能错 ——
最终仍要人读原文确认。

用法：
    PY tests/review_new_docs.py tests/eval/heldout/*.md
    PY tests/review_new_docs.py --dir tests/eval/heldout --limit 5
    PY tests/review_new_docs.py doc.pdf --out outputs/review.md --llm

默认**纯规则**（四个 LLM 开关全关），`--llm` 才开模型抽取。
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docviz.analyzers.entities import (  # noqa: E402
    _ORG_BAD_HEAD, _ORG_CLAUSE_VERB, _ORG_JUNK, _is_name,
)
from docviz.analyzers.entities import extract_entities  # noqa: E402
from docviz.analyzers.keywords import keywords_and_cloud  # noqa: E402
from docviz.analyzers.topics import topic_distribution  # noqa: E402
from docviz.config import Config  # noqa: E402
from docviz.extractors import extract_file  # noqa: E402
from docviz.planner import build_chart_plan, build_recordsets  # noqa: E402
from docviz.planner.records import _VERB_OBJ  # noqa: E402


# ---------------------------------------------------------------- 判据

# 复合单位：`米/秒`、`吨/年`、`元/平方米`。只用来判"量纲是不是被截断了"。
_COMPOUND_RE = re.compile(
    r"(立方米|千米|公里|平方米|吨|元|人|瓦|米)/(秒|小时|年|人|平方米|平方公里)")
# 只作谓语的收尾词。`支出/投入/收入/销售/生产` 不算 —— 它们常是名词中心语。
_TAIL_PREDICATE = ("超过", "突破", "达到", "增长", "下降", "提高", "降低",
                   "减少", "增加", "回落", "上升", "取得", "完成", "实现", "录得")


def _entity_flags(kind: str, name: str) -> list[str]:
    """实体像不像一个"该被看见的名字"。标出来的都要人再看一眼。"""
    flags: list[str] = []
    if kind == "orgs":
        if any(k in name for k in _ORG_JUNK):
            flags.append("含描述性标记")
        if name and name[0] in _ORG_BAD_HEAD:
            flags.append("坏首字")
        if any(v in name for v in _ORG_CLAUSE_VERB):
            flags.append("含谓语")
        if len(name) > 14:
            flags.append("过长")
    elif kind == "persons":
        if not _is_name(name):
            flags.append("不像人名")
        if len(name) > 4:
            flags.append("过长")
        if re.search(r"\d", name):
            flags.append("含数字")
    elif kind == "places":
        if len(name) > 10:
            flags.append("过长")
        if any(ch in name for ch in "的和及"):
            flags.append("含虚词")
    return flags


def _fact_flags(row: dict) -> list[str]:
    flags: list[str] = []
    subj = str(row.get("主体") or "")
    sent = str(row.get("原句") or "")
    metric = str(row.get("指标") or "")
    if subj.startswith("（未指明）"):
        flags.append("未指明")
    if re.search(r"\d", subj):
        flags.append("主体含数字")
    if len(subj) > 12:
        flags.append("主体过长")
    # 只认"几乎只作谓语"的词。`支出/投入/收入/销售` 既是动词也是名词，
    # `国家财政科学技术支出` 是干净主语，不能标。
    if subj.endswith(_TAIL_PREDICATE):
        flags.append("主体以谓语收尾")
    if "的" in subj:
        flags.append("主体含『的』")
    # 原句里有 `米/秒` 这类复合单位，而这条事实的指标恰好是它的**前缀单一单位**
    # （指标「长度(公里)」+ 原句「米/秒」不算；指标「长度(米)」+ 原句「米/秒」才算）。
    # 早期写成"整句有 / 就标"，一条句子里所有事实都被标上，噪声太大。
    m = _COMPOUND_RE.search(sent)
    if m and "/" not in metric and m.group(1) in metric:
        flags.append("量纲可能被截断")
    return flags


def _dedup_keys(rows: list[dict]) -> Counter:
    return Counter(
        (str(r.get("主体") or ""), str(r.get("指标") or ""), str(r.get("数值") or ""))
        for r in rows
    )


# ---------------------------------------------------------------- 单份文档

def review_one(path: Path, cfg: Config) -> dict:
    t0 = time.perf_counter()
    model = extract_file(str(path), cfg)
    ents = extract_entities(model, cfg)
    kw = keywords_and_cloud(model, cfg)
    topics = topic_distribution(model, cfg, kw)
    rss = build_recordsets(
        model, ents,
        {"topics": (topics or {}).get("topics") or [], "keywords": kw, "entities": ents},
        cfg,
    )
    plan = build_chart_plan(model, rss, kw, cfg.max_chart_findings)

    rows: list[dict] = []
    for rs in rss:
        if rs.source in ("triples", "table"):
            rows.extend(rs.rows)
    dups = {k: n for k, n in _dedup_keys(rows).items() if n > 1}

    flagged_facts = []
    for r in rows:
        fl = _fact_flags(r)
        if fl:
            flagged_facts.append({
                "flags": fl, "subject": r.get("主体"), "metric": r.get("指标"),
                "value": r.get("数值"), "unit": r.get("单位"),
                "sent": str(r.get("原句") or "")[:80],
            })

    flagged_ents = []
    for kind in ("orgs", "places", "persons"):
        for e in ents.get(kind) or []:
            fl = _entity_flags(kind, str(e.get("name") or ""))
            if fl:
                flagged_ents.append({"kind": kind, "name": e.get("name"),
                                     "count": e.get("count"), "flags": fl})

    return {
        "path": path,
        "title": model.title or path.stem,
        "chars": len(model.text()),
        "elapsed": round(time.perf_counter() - t0, 2),
        "recordsets": [{"source": rs.source, "rows": len(rs.rows),
                        "columns": rs.columns, "types": rs.types, "warn": rs.warn}
                       for rs in rss],
        # 全量实体清单：审阅台要让人"读一遍名字"，不能只显示被自己判据标出来的
        "all_entities": {k: [e.get("name") for e in (ents.get(k) or [])]
                         for k in ("orgs", "places", "persons")},
        "facts": len(rows),
        "unspecified": sum(1 for r in rows if str(r.get("主体") or "").startswith("（未指明）")),
        "flagged_facts": flagged_facts,
        "dups": dups,
        "entities": {k: len(ents.get(k) or []) for k in ("orgs", "places", "persons")},
        "flagged_ents": flagged_ents,
        "findings": plan.get("findings") or [],
        "errors": [],
    }


# ---------------------------------------------------------------- 渲染

def _md_table(header: list[str], rows: list[list[str]]) -> list[str]:
    out = ["| " + " | ".join(header) + " |",
           "|" + "|".join("---" for _ in header) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c).replace("|", "\\|") for c in r) + " |")
    return out


def render(results: list[dict], mode: str) -> str:
    lines = [
        "# 未见文档审阅表",
        "",
        f"生成时间：{datetime.now():%Y-%m-%d %H:%M}　模式：**{mode}**　文档数：{len(results)}",
        "",
        "> 标出来的不一定错，没标出来的也可能错。这张表只是把「该人看一眼」的地方聚在一起，",
        "> 最终仍要回原文确认。**先标 gold 再看系统输出**的盲测纪律不变。",
        "",
        "## 总览",
        "",
    ]
    summary = []
    for r in results:
        summary.append([
            r["path"].name, f"{r['chars']:,}", r["facts"], r["unspecified"],
            len(r["flagged_facts"]), sum(r["entities"].values()),
            len(r["flagged_ents"]), len(r["findings"]), f"{r['elapsed']}s",
        ])
    lines += _md_table(
        ["文档", "字符", "事实", "未指明", "可疑事实", "实体", "可疑实体", "图", "耗时"],
        summary,
    )

    for i, r in enumerate(results, 1):
        lines += ["", f"## {i}. {r['path'].name}", "",
                  f"**标题**：{r['title']}　**字符**：{r['chars']:,}　"
                  f"**事实**：{r['facts']}（未指明 {r['unspecified']}）　"
                  f"**图**：{len(r['findings'])}", ""]
        if r["recordsets"]:
            rs_txt = "；".join(
                f"{x['source']} {x['rows']} 行" + (f"（⚠ {x['warn']}）" if x["warn"] else "")
                for x in r["recordsets"])
            lines.append(f"- **记录集**：{rs_txt}")
        # 全量实体：人要能把名字读一遍，而不是只看被规则标出来的那几条
        for kind, label in (("orgs", "机构"), ("places", "地名"), ("persons", "人名")):
            names = r["all_entities"].get(kind) or []
            if names:
                shown = "、".join(str(x) for x in names[:20])
                more = f" …（共 {len(names)}）" if len(names) > 20 else ""
                lines.append(f"- **{label}（{len(names)}）**：{shown}{more}")

        if r["findings"]:
            lines.append("- **图与结论**：")
            for f in r["findings"]:
                lines.append(f"  - `{f.get('kind')}` **{f.get('title')}** — {f.get('claim')}")

        if r["flagged_ents"]:
            lines += ["", f"### 可疑实体（{len(r['flagged_ents'])}）", ""]
            lines += _md_table(
                ["类型", "名称", "次数", "标记"],
                [[x["kind"], x["name"], x["count"], "、".join(x["flags"])]
                 for x in r["flagged_ents"]],
            )

        if r["flagged_facts"]:
            lines += ["", f"### 可疑事实（{len(r['flagged_facts'])}）", ""]
            lines += _md_table(
                ["标记", "主体", "指标", "值", "原句"],
                [["、".join(x["flags"]), x["subject"], x["metric"],
                  f"{x['value']}{x['unit'] or ''}", x["sent"]]
                 for x in r["flagged_facts"][:40]],
            )
            if len(r["flagged_facts"]) > 40:
                lines.append(f"\n> 只显示前 40 条，共 {len(r['flagged_facts'])} 条。")

        if r["dups"]:
            lines += ["", f"### 重复事实（{len(r['dups'])} 组）", ""]
            lines += _md_table(
                ["主体", "指标", "值", "出现次数"],
                [[k[0], k[1], k[2], n] for k, n in list(r["dups"].items())[:20]],
            )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- 入口

def _collect(args) -> list[Path]:
    if args.paths:
        return [Path(p) for p in args.paths]
    root = Path(args.dir)
    return sorted(root.glob("*.md"))[: args.limit]


def main() -> int:
    ap = argparse.ArgumentParser(description="未见文档审阅台")
    ap.add_argument("paths", nargs="*", help="要审阅的文件")
    ap.add_argument("--dir", default="tests/eval/heldout", help="目录（未给 paths 时用）")
    ap.add_argument("--limit", type=int, default=10, help="目录模式最多取几份")
    ap.add_argument("--out", default="", help="输出 Markdown 路径")
    ap.add_argument("--llm", action="store_true", help="开启模型抽取（默认纯规则）")
    args = ap.parse_args()

    files = _collect(args)
    if not files:
        print("没有找到文件")
        return 1

    cfg = Config.load()
    if args.llm:
        cfg.llm.enabled = False
        cfg.llm.subject_resolve = False
        cfg.llm.extract_resolve = True
        mode = "纯规则 + 模型抽取"
    else:
        # 四个开关一起关 —— 只关 enabled 会让 extract_resolve 偷偷跑模型，
        # 报出来的"纯规则"其实混着模型输出（项目里踩过这个坑）。
        cfg.llm.enabled = False
        cfg.llm.subject_resolve = False
        cfg.llm.subject_auto = False
        cfg.llm.extract_resolve = False
        mode = "纯规则"

    results = []
    for p in files:
        try:
            results.append(review_one(p, cfg))
        except Exception as exc:
            print(f"[跳过] {p.name}: {exc}")

    body = render(results, mode)
    out = Path(args.out) if args.out else Path("outputs") / f"review-{datetime.now():%Y%m%d-%H%M}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(body, encoding="utf-8")

    print(f"审阅 {len(results)} 份 → {out}")
    print(f"{'文档':28s} {'事实':>5s} {'未指明':>6s} {'可疑事实':>8s} {'可疑实体':>8s} {'图':>4s}")
    for r in results:
        print(f"{r['path'].name:28s} {r['facts']:5d} {r['unspecified']:6d} "
              f"{len(r['flagged_facts']):8d} {len(r['flagged_ents']):8d} {len(r['findings']):4d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
