"""新文档上的规则 vs 大模型归位对比。

跟评估集的区别：这里的文档**没有 gold**，系统也从未见过它们。
所以不打分，只做三件事 —— 这三点不需要 gold 也能看出差别：

1. 「（未指明）」占比掉了多少（规则抽不出主体的比例）
2. 逐条看同一个数值，两边给的主体分别是什么（人工可判对错）
3. 主体变准之后，自动出的图有没有变多 / 变好

用法：
    python tests/eval/compare_unseen.py              # 全部
    python tests/eval/compare_unseen.py content_7082737
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from docviz.config import Config  # noqa: E402
from docviz.extractors import extract_file  # noqa: E402
from docviz.analyzers import extract_entities  # noqa: E402
from docviz.planner import build_chart_plan, build_recordsets  # noqa: E402

UNSEEN = ROOT / "tests" / "eval" / "unseen"
OUT = ROOT / "tests" / "eval" / "COMPARE_UNSEEN.md"

_UNRESOLVED = "（未指明）"


def run(path: Path, cfg: Config, use_llm: bool) -> dict:
    cfg.llm.subject_resolve = use_llm
    model = extract_file(str(path), cfg)
    ents = extract_entities(model, cfg)
    sets = build_recordsets(model, ents, {"entities": ents}, cfg)
    tri = next((s for s in sets if s.source == "triples"), None)
    plan = build_chart_plan(model, sets, {}, cfg.max_chart_findings)
    rows = list(tri.rows) if tri else []
    return {
        "rows": rows,
        "note": tri.note if tri else "",
        "n_findings": len((plan or {}).get("findings") or []),
        "titles": [f.get("title") or f.get("headline") or ""
                   for f in ((plan or {}).get("findings") or [])],
    }


def main() -> int:
    names = sys.argv[1:]
    files = ([UNSEEN / f"{n}.md" for n in names] if names
             else sorted(UNSEEN.glob("*.md")))
    if not files:
        print(f"没有找到语料：{UNSEEN}")
        return 1

    cfg = Config.load()
    cfg.llm.enabled = False          # 不跑摘要，只测归位
    # 长文档（统计公报 5 万字、1400+ 数值）全量归位要上百次请求，
    # 这里设上限控成本。**会影响绝对值**：被截断的部分仍用规则主体，
    # 所以长文档上的提升是被稀释后的下限，不是真实上限。
    cfg.llm.subject_max_slots = 120
    lines: list[str] = []
    total = {"rule_unres": 0, "llm_unres": 0, "rule_n": 0, "llm_n": 0,
             "rule_f": 0, "llm_f": 0}

    for f in files:
        print(f"--- {f.stem} 纯规则…")
        a = run(f, cfg, False)
        print(f"--- {f.stem} 开 LLM 归位…")
        b = run(f, cfg, True)

        ra = {id(r): r for r in a["rows"]}
        un_a = sum(1 for r in a["rows"] if r["主体"] == _UNRESOLVED)
        un_b = sum(1 for r in b["rows"] if r["主体"] == _UNRESOLVED)
        total["rule_n"] += len(a["rows"]); total["llm_n"] += len(b["rows"])
        total["rule_unres"] += un_a; total["llm_unres"] += un_b
        total["rule_f"] += a["n_findings"]; total["llm_f"] += b["n_findings"]

        title = f.read_text(encoding="utf-8").split("\n", 1)[0].lstrip("# ").strip()
        lines += [
            f"## {f.stem}",
            "",
            f"> {title}",
            "",
            "| | 纯规则 | 开 LLM 归位 |",
            "|---|---:|---:|",
            f"| 抽出事实条数 | {len(a['rows'])} | {len(b['rows'])} |",
            f"| 主体「{_UNRESOLVED}」 | {un_a}（{un_a / max(1, len(a['rows'])):.0%}） "
            f"| {un_b}（{un_b / max(1, len(b['rows'])):.0%}） |",
            f"| 自动出的图 | {a['n_findings']} | {b['n_findings']} |",
            "",
            "### 主体逐条对照",
            "",
            "| 数值 | 规则给的主体 | LLM 给的主体 |",
            "|---|---|---|",
        ]
        # 两条通道抽的是同一批数值。只按数值配对会把不同句子的同值数值配到一起
        # （1.0% 在文档里出现十几次），所以再加"指标"缩小范围。
        by_key: dict[tuple, list[str]] = {}
        for r in a["rows"]:
            k = (round(float(r["数值"]), 4), r.get("指标", ""))
            by_key.setdefault(k, []).append(r["主体"])
        shown = 0
        for r in b["rows"]:
            k = (round(float(r["数值"]), 4), r.get("指标", ""))
            if not by_key.get(k) or shown >= 20:
                continue
            rule_subj = by_key[k].pop(0)
            if rule_subj == r["主体"]:
                continue
            lines.append(f"| {r['数值']} | {rule_subj} | **{r['主体']}** |")
            shown += 1
        if shown == 0:
            lines.append("| — | 两边一致 | — |")
        lines += ["", "### 自动出的图", "", "| 纯规则 | 开 LLM 归位 |", "|---|---|"]
        ta, tb = a["titles"], b["titles"]
        for i in range(max(len(ta), len(tb))):
            x = ta[i] if i < len(ta) else "—"
            y = tb[i] if i < len(tb) else "—"
            mark = "" if x == y else " ← 变化"
            lines.append(f"| {x or '—'} | {y or '—'}{mark} |")
        lines.append("")

    head = [
        "# 新文档对比：纯规则 vs 开启大模型论元归位",
        "",
        "语料：`tests/eval/unseen/`，全部为系统从未见过的真实文档（统计公报 / 财经新闻 /",
        "科技新闻 / 数据解读），**没有 gold**，因此不打分 —— 看的是「未指明」占比、",
        "逐条主体差异、以及出图数量的变化。",
        "",
        "> **口径说明**：长文档（统计公报约 5 万字、1400+ 个数值）只归位前 120 个槽位，",
        "> 其余仍用规则主体。所以长文档上的提升是**被稀释后的下限**。",
        "",
        "## 总计",
        "",
        "| | 纯规则 | 开 LLM 归位 |",
        "|---|---:|---:|",
        f"| 事实条数 | {total['rule_n']} | {total['llm_n']} |",
        f"| 主体未指明 | {total['rule_unres']} "
        f"({total['rule_unres'] / max(1, total['rule_n']):.0%}) "
        f"| {total['llm_unres']} ({total['llm_unres'] / max(1, total['llm_n']):.0%}) |",
        f"| 自动出的图 | {total['rule_f']} | {total['llm_f']} |",
        "",
        "---",
        "",
    ]
    OUT.write_text("\n".join(head + lines), encoding="utf-8")
    print("\n".join(head[:16]))
    print(f"\n报告已写入 {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
