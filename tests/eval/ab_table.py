"""A/B：竖排表格还原 + 表头判定严格化，逐文档对照。

为什么要这个脚本：这两处改动都可能让召回变动，但原因完全不同 ——
* 竖排还原是**增量**（表格里的数以前根本没进记录集）；
* 表头判定改严格（`to_num` → `looks_numeric`）可能让原本"蒙对"的表头
  不再被当成表头，属于**可能退化**的改动。
混在一起看总分会把两种账算成一笔，必须逐文档分开测。

用法：
    python tests/eval/ab_table.py                    # 全部开 vs 全部关
    python tests/eval/ab_table.py --off header       # 只关表头严格化
    python tests/eval/ab_table.py --off vlayout,bare
    python tests/eval/ab_table.py --gold-dir gold_heldout2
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


def _run(path: Path, cfg: Config) -> tuple[float, float, int, int, int]:
    gold = json.loads(path.read_text(encoding="utf-8"))
    model = extract_file(str(ROOT / gold["doc"]), cfg)
    ecfg = Config.load()
    ecfg.top_entities = E._ENTITY_LIMIT
    ents = extract_entities(model, ecfg)
    sets = build_recordsets(model, ents, {"entities": ents}, cfg)
    rows = E.eval_triples(gold, sets, {v for v in E._literal_values(model.text())})
    rec = next((r for r in rows if "忠实性" in r["channel"]), None)
    sub = next((r for r in rows if "主体（" in r["channel"]), None)
    ntbl = sum(len(s.rows) for s in sets if s.source == "table")
    return (rec["r"] if rec else 0.0,
            (sub["p"] if sub and sub["p"] is not None else 0.0),
            int(rec["npred"].split("/")[0].replace("抽中", "")) if rec else 0,
            int(rec["npred"].split("/")[1]) if rec else 0,
            ntbl)


def _install_off(off: set[str]) -> None:
    """把指定改动退回旧口径。"""
    if "header" in off:
        def _old_header(row):
            if len(row) < 2:
                return False
            ne = [c for c in row if c]
            if len(ne) < 2:
                return False
            return all(len(c) <= 12 and R.to_num(c) is None for c in ne)
        R._looks_header = _old_header

    if "vlayout" in off:
        R._vertical_blocks = lambda model: []

    if "bare" in off:
        import docviz.planner.vlayout as V
        V.is_bare_number = lambda s: False
        R.is_bare_number = lambda s: False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold-dir", default="gold")
    ap.add_argument("--off", default="header,vlayout,bare")
    args = ap.parse_args()
    off = {s.strip() for s in args.off.split(",") if s.strip()}

    gdir = Path(__file__).parent / args.gold_dir
    cfg = Config.load()
    cfg.llm.enabled = False
    cfg.llm.subject_resolve = False

    saved = {"_looks_header": R._looks_header, "_vertical_blocks": R._vertical_blocks,
             "is_bare_number": R.is_bare_number}

    print(f"{'文档':26} {'召回 关→开':>16} {'主体 关→开':>16}  命中/标准     表行 关→开")
    tot_off = tot_on = 0
    n_off = n_on = 0
    bad = []
    for f in sorted(gdir.glob("*.json")):
        _install_off(off)
        r0, p0, h0, g0, t0 = _run(f, cfg)
        for k, v in saved.items():           # 恢复全开
            setattr(R, k, v)
        import docviz.planner.vlayout as V
        if "bare" in off:
            V.is_bare_number = saved["is_bare_number"]
        r1, p1, h1, g1, t1 = _run(f, cfg)
        tot_off += h0
        tot_on += h1
        n_off += g0
        n_on += g1
        flag = "  "
        if h1 < h0 or p1 < p0 - 1e-9:
            flag = "!!"
            bad.append(f.stem)
        print(f"{flag}{f.stem:24} {r0:.2f} → {r1:.2f}      {p0:.2f} → {p1:.2f}      "
              f"{h0}/{g0} → {h1}/{g1}     {t0} → {t1}")
    print(f"\n合计召回：{tot_off}/{n_off} = {tot_off/max(n_off,1):.3f}"
          f"  →  {tot_on}/{n_on} = {tot_on/max(n_on,1):.3f}")
    if bad:
        print("绝对命中数或主体下降的文档：", ", ".join(bad))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
