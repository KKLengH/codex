"""主体归位逐条诊断：gold 主体 vs 规则主体 vs 大模型主体。

用法：
    python tests/eval/diag_subject.py --gold-dir gold_heldout
    python tests/eval/diag_subject.py --gold-dir gold_heldout --no-llm
    python tests/eval/diag_subject.py --gold-dir gold_heldout --match strict

匹配口径与 eval.py 完全共用（_same_value / _subj_sim / 一对一分配），
避免"评估说 0.93、诊断说 0.70"这种两套尺子的尴尬。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))

import eval as E  # noqa: E402
from docviz.analyzers import extract_entities, keywords_and_cloud, topic_distribution  # noqa: E402
from docviz.config import Config  # noqa: E402
from docviz.extractors import extract_file  # noqa: E402
from docviz.planner import build_recordsets  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold-dir", default="gold_heldout")
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--match", default="fair", choices=("fair", "strict"))
    ap.add_argument("--dump", default="")
    args = ap.parse_args()
    E._MATCH = args.match

    cfg = Config.load()
    if args.no_llm:
        cfg.llm.enabled = False
        cfg.llm.subject_resolve = False
        cfg.llm.subject_auto = False
        # **`extract_resolve` 必须一起关**：它开着时模型会自己抽事实并覆盖主体，
        # 于是"纯规则诊断"里混进 `src=大模型` 的行 —— 实测这样报出来 0.907，
        # 而 eval 的纯规则口径只有 0.68。两把尺子量同一个东西，差的 0.23 全是模型。
        cfg.llm.extract_resolve = False
    else:
        cfg.llm.subject_resolve = True
        cfg.llm.subject_auto = False

    gdir = Path(__file__).parent / args.gold_dir
    detail, ok, tot = [], 0, 0
    for gf in sorted(gdir.glob("*.json")):
        gold = json.loads(gf.read_text(encoding="utf-8"))
        model = extract_file(str(ROOT / gold["doc"]), cfg)
        ecfg = Config.load()
        ecfg.top_entities = 500
        ents = extract_entities(model, ecfg)
        kw = keywords_and_cloud(model, cfg)
        tp = topic_distribution(model, cfg, kw)
        sets = build_recordsets(model, ents,
                                {"topics": tp.get("topics") or [], "keywords": kw,
                                 "entities": ents}, cfg)
        rs = next((x for x in sets if x.source == "triples"), None)
        rows = rs.rows if rs else []
        vals: list[float | None] = []
        for r in rows:
            try:
                vals.append(float(r.get("数值", "")))
            except (TypeError, ValueError):
                vals.append(None)

        items = gold.get("triples") or []
        pairs = []
        for i, it in enumerate(items):
            gv = float(it["value"])
            for j, rv in enumerate(vals):
                if rv is not None and E._same_value(rv, gv):
                    pairs.append((E._subj_sim(it["subject"], rows[j].get("主体", "")), i, j))
        pairs.sort(reverse=True)
        used: set[int] = set()
        hit: dict[int, int] = {}
        for sim, i, j in pairs:
            if i in hit or j in used:
                continue
            hit[i] = j
            used.add(j)

        for i, it in enumerate(items):
            tot += 1
            gs = it["subject"]
            if i not in hit:
                detail.append({"doc": gf.stem, "gold": gs, "value": it["value"],
                               "pred": None, "kind": "D 数值未抽到", "src": "",
                               "sent": ""})
                continue
            r = rows[hit[i]]
            sim = E._subj_sim(gs, r.get("主体", ""))
            if sim >= E._SUBJ_HIT:
                ok += 1
                kind = "OK"
            elif str(r.get("主体", "")).startswith("（未指明"):
                kind = "A 未指明"
            else:
                kind = "B 主体不同"
            detail.append({"doc": gf.stem, "gold": gs, "value": it["value"],
                           "pred": r.get("主体"), "pred_value": r.get("数值"),
                           "sim": round(sim, 2), "kind": kind,
                           "src": r.get("主体来源", ""),
                           "sent": str(r.get("原句", ""))[:130]})

    from collections import Counter
    print(f"主体命中 {ok}/{tot} = {ok/tot:.3f}" if tot else "无数据")
    for k, v in sorted(Counter(d["kind"] for d in detail).items()):
        print(f"  {k}: {v}")
    print("\n非 OK 明细：")
    for d in detail:
        if d["kind"] == "OK":
            continue
        print(f"[{d['kind']}] {d['doc']}  gold={d['gold']!r}={d['value']}  "
              f"pred={d['pred']!r} 实际数值={d.get('pred_value')} "
              f"sim={d.get('sim')} src={d['src']}")
        if d["sent"]:
            print(f"    句：{d['sent']}")
    if args.dump:
        Path(args.dump).write_text(json.dumps(detail, ensure_ascii=False, indent=1),
                                   encoding="utf-8")
        print(f"\n已写出 {args.dump}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
