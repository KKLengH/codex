"""一次性取数：把案例正文要用的全部数字算出来，落成一个 facts.json。

为什么单独写这个脚本：案例正文里的每个数字都要能回溯，不能边写边猜。
跑一次，全部指标一次算清，后面写文档只引用这个 json。
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

OUT = Path("D:/workbuddy-agent/tmp/facts.json")


def load_docviz_json(html_path: Path) -> dict:
    """docviz 报告把整份结果以 JSON 塞在 script 里，直接取出来，不用重新分析。"""
    s = html_path.read_text(encoding="utf-8")
    for m in re.finditer(r"<script[^>]*>(.*?)</script>", s, re.S):
        b = m.group(1).strip()
        if b.startswith('{"schema"'):
            return json.loads(b)
    raise SystemExit(f"没在 {html_path} 里找到数据")


def concentration(counts: list[int]) -> dict:
    """集中度：CR10 + 有效单位数（1/HHI）。

    为什么用 1/HHI 而不是 HHI 本身：HHI 在几百个单位时是 0.00x，
    读起来没有量纲。1/HHI 等于"等效于多少个等规模单位"，可以直接说人话。
    """
    total = sum(counts)
    if not total:
        return {}
    shares = [c / total for c in counts]
    hhi = sum(x * x for x in shares)
    return {
        "total": total,
        "units": len(counts),
        "cr5": round(sum(shares[:5]) * 100, 1),
        "cr10": round(sum(shares[:10]) * 100, 1),
        "cr20": round(sum(shares[:20]) * 100, 1),
        "hhi": round(hhi, 5),
        "eff_n": round(1 / hhi) if hhi else 0,
    }


def top_list(items: list[dict], key: str, n: int = 15) -> list[dict]:
    return [{"name": x[key], "count": x["count"], "share": x.get("share")} for x in items[:n]]


def build(roster: dict, label: str) -> dict:
    school = roster.get("school") or {}
    region = roster.get("region") or {}
    out = {"label": label}

    tops = school.get("top") or []
    # **分母必须是全量。** 用 top 列表算 CR10 会得到"前 10 占前 30 的比例"，
    # 数值虚高 4 倍（实测 42.3% vs 真实的 6.0%）。
    allu = school.get("all") or tops
    all_counts = [x["count"] for x in allu]
    out["school"] = {
        "total": school.get("total"),
        "distinct": school.get("distinct"),
        "caliber": school.get("caliber", ""),
        "top15": top_list(tops, "name", 15),
        "conc": concentration(all_counts) if all_counts else {},
    }
    out["region"] = {
        "coverage": region.get("coverage"),
        "unknown": region.get("unknown"),
        "top15": top_list(region.get("regions") or [], "region", 15),
        "conc": concentration([x["count"] for x in region.get("regions") or []]),
    }
    # disc_keywords 是 list，不是 dict
    discs = roster.get("disc_keywords") or []
    out["disc"] = [{"discipline": x.get("discipline"), "count": x.get("count"),
                    "keywords": (x.get("keywords") or [])[:8],
                    "signature": (x.get("signature") or [])[:6]}
                   for x in discs]

    pg = roster.get("policy_gap") or {}
    out["policy"] = {"total": pg.get("total"),
                     "directions": pg.get("directions") or [],
                     "gaps": pg.get("gaps") or [],
                     "note": pg.get("note", "")}

    rr = roster.get("research_regions") or {}
    out["research_regions"] = {"top": (rr.get("regions") or [])[:10],
                               "hit_items": rr.get("hit_items"),
                               "hit_share": rr.get("hit_share")}

    hot = roster.get("hot") or {}
    out["hot"] = {"top": (hot.get("top") or [])[:15],
                  "nouns": (hot.get("nouns") or [])[:10]}

    pr = roster.get("pairs") or {}
    out["pairs"] = (pr.get("top") or [])[:10]

    out["by_type"] = [{"type": x.get("type"), "count": x.get("count"),
                       "words": (x.get("words") or [])[:6],
                       "discs": (x.get("discs") or [])[:5]}
                      for x in (roster.get("by_type") or [])]
    return out


def main() -> int:
    facts: dict = {}

    # ---- 一、2023 国社科（报告已有，直接解析）----
    gs = sorted((ROOT / "outputs").glob(
        "2023年国家社科基金年度项目立项名单-分析报告-*.html"))[-1]
    d = load_docviz_json(gs)
    facts["guoshe2023"] = build(d.get("roster") or {}, "2023 年国家社科基金年度项目")
    facts["guoshe2023"]["_source"] = gs.name
    print(f"[1/2] 国社科 2023 解析完成：{facts['guoshe2023']['school']['total']} 项")

    # ---- 二、2025 教育部（6 份合并，现算一次）----
    from docviz.analyzers.roster_insight import build_roster_insights
    from docviz.config import Config
    from merge_docs import merge

    moe_dir = ROOT / "tests" / "eval" / "moe"
    paths = sorted(str(p) for p in moe_dir.glob("*.pdf"))
    cfg = Config.load()
    data = merge(paths, cfg)
    main_rs = data["groups"][0]["rs"]
    ins = build_roster_insights(None, [main_rs], cfg=cfg)
    facts["moe2025"] = build(ins, "2025 年教育部人文社科项目")
    facts["moe2025"]["_source"] = f"{len(paths)} 份 PDF 合并"
    facts["moe2025"]["rows_total"] = data["total"]
    facts["moe2025"]["groups"] = len(data["groups"])
    print(f"[2/2] 教育部 2025 完成：{data['total']} 条 / {len(data['groups'])} 组")

    OUT.write_text(json.dumps(facts, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n已写入 {OUT}")

    # ---- 打印关键指标，方便直接看 ----
    for k in ("guoshe2023", "moe2025"):
        f = facts[k]
        print(f"\n===== {f['label']} =====")
        print("  机构集中度:", f["school"]["conc"])
        print("  区域集中度:", f["region"]["conc"])
        print("  区域覆盖:", f["region"]["coverage"], "% / 未识别", f["region"]["unknown"])
        print("  Top5 机构:", [(x["name"], x["count"]) for x in f["school"]["top15"][:5]])
        print("  Top5 省份:", [(x["name"], x["count"]) for x in f["region"]["top15"][:5]])
        print("  政策方向数:", len(f["policy"]["directions"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
