"""A/B：方向建模（数值带符号）开 vs 关，逐文档对照。

为什么要这个脚本：改完只看总分会骗人。方向建模会让"下降1.8%"从 +1.8 变成 -1.8，
如果某份 gold 是按"正数 + 主体里写下降"标注的，这份文档的召回就会**假性下跌**——
那是尺子的约定不一致，不是抽取退化。必须逐文档看是"哪份、哪几条"。

用法：
    python tests/eval/ab_direction.py
    python tests/eval/ab_direction.py --gold-dir gold_heldout
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import eval as E                                      # noqa: E402
from docviz.config import Config                      # noqa: E402
from docviz.extractors import extract_file            # noqa: E402
from docviz.analyzers import extract_entities         # noqa: E402
from docviz.planner import build_recordsets           # noqa: E402
from docviz.planner import records as R               # noqa: E402


def _run(path: Path, cfg: Config) -> tuple[float, float, int, int]:
    gold = json.loads(path.read_text(encoding="utf-8"))
    model = extract_file(str(ROOT / gold["doc"]), cfg)
    ecfg = Config.load()
    ecfg.top_entities = E._ENTITY_LIMIT
    ents = extract_entities(model, ecfg)
    sets = build_recordsets(model, ents, {"entities": ents}, cfg)
    rows = E.eval_triples(gold, sets, {v for v in E._literal_values(model.text())})
    rec = next((r for r in rows if "忠实性" in r["channel"]), None)
    sub = next((r for r in rows if "主体（" in r["channel"]), None)
    return (rec["r"] if rec else 0.0,
            (sub["p"] if sub else 0.0),
            int(rec["npred"].split("/")[0].replace("抽中", "")) if rec else 0,
            int(rec["npred"].split("/")[1]) if rec else 0)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold-dir", default="gold")
    args = ap.parse_args()
    gdir = Path(__file__).parent / args.gold_dir

    cfg = Config.load()
    cfg.llm.enabled = False
    cfg.llm.subject_resolve = False

    on_s, on_a = R.sign_of, R.sign_at
    off = lambda *a, **k: 0                     # noqa: E731
    print(f"{'文档':28} {'召回 关→开':>16} {'主体 关→开':>16}  命中/标准")
    tot_off = tot_on = 0
    n_off = n_on = 0
    for f in sorted(gdir.glob("*.json")):
        R.sign_of, R.sign_at = off, off
        r0, p0, h0, g0 = _run(f, cfg)
        R.sign_of, R.sign_at = on_s, on_a
        r1, p1, h1, g1 = _run(f, cfg)
        tot_off += h0
        tot_on += h1
        n_off += g0
        n_on += g1
        mark = "  " if (r1 >= r0 - 1e-9 and p1 >= p0 - 1e-9) else "!!"
        print(f"{mark}{f.stem:26} {r0:.2f} → {r1:.2f}      {p0:.2f} → {p1:.2f}      "
              f"{h0}/{g0} → {h1}/{g1}")
    R.sign_of, R.sign_at = on_s, on_a
    print(f"\n合计召回：{tot_off}/{n_off} = {tot_off/max(n_off,1):.3f}"
          f"  →  {tot_on}/{n_on} = {tot_on/max(n_on,1):.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
