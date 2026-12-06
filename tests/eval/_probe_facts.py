"""临时探针：看规则侧主体与图表视角（不写任何文件，不碰留出集）。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from docviz.config import Config
from docviz.extractors import extract_file
from docviz.planner import build_chart_plan, build_recordsets


def run(path: str, llm: bool = False, max_items: int = 8, auto: bool = False):
    cfg = Config.load()
    cfg.llm.enabled = llm
    cfg.llm.subject_resolve = llm
    cfg.llm.subject_auto = auto
    m = extract_file(path)
    ents = {}
    try:
        from docviz.analyzers import entities
        ents = entities.analyze(m) or {}
    except Exception:
        pass
    rs = build_recordsets(m, ents, {}, cfg)
    plan = build_chart_plan(m, rs, {}, max_items)
    print(f"\n===== {Path(path).name}  (llm={llm}) =====")
    for x in plan["recordsets"]:
        if x["source"] == "triples":
            print(f"  triples rows={x['rows']}  {x['note']}")
            for r in x["preview"][:8]:
                print(f"    {r['主体']:<22s} | {r['指标']:<12s} | {r['数值']}")
    print("  --- 图 ---")
    for f in plan["findings"]:
        print(f"    [{f['kind']:<12s}] {f['title']}  (sal={f['salience']})")
        if f["kind"] == "subject":
            print("      ", f["claim"])
            print("      ", f["basis"])
            for r in f["table"]["rows"][:6]:
                print("       row:", r)


if __name__ == "__main__":
    llm = "--llm" in sys.argv
    auto = "--auto" in sys.argv
    for a in sys.argv[1:]:
        if a.startswith("--"):
            continue
        run(a, llm, auto=auto)
