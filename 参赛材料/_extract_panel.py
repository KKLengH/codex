"""取三年面板数据：国社科 2023/2024/2025 + 教育部 2024/2025。

**一次只跑一个来源**（`python _extract_panel.py 国社科2024`）。
原因：一个进程里连做五份提取会 OOM（OpenBLAS 内存分配失败），
每份单独起进程、各自落一个 json，最后再合并。

**口径纪律**：不同年份发布的名单项目类别不同（2023 含重点+一般，2024 只有青年+一般，
2025 含重点+一般+青年）。所以除了总量，还要把"项目类别"分布一并记下来，
分析时按可比子集（一般项目）再算一遍，不能拿总量直接比。
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

TMP = Path("D:/workbuddy-agent/tmp")

SOURCES = {
    "国社科2023": ["现场演示/2023年国家社科基金年度项目立项名单.pdf"],
    "国社科2024": ["tests/eval/nopss2024/nopss24_yiban.pdf",
                   "tests/eval/nopss2024/nopss24_qingnian.pdf"],
    "国社科2025": ["tests/eval/nopss/1_2025年国家社会科学基金重点项目立项名单_pdf.pdf",
                   "tests/eval/nopss/2_2025年国家社会科学基金一般项目立项名单_pdf.pdf",
                   "tests/eval/nopss/3_2025年国家社会科学基金青年项目立项名单_pdf.pdf"],
    # 与 2023 同口径（当年名单只含重点+一般，不含青年）
    "国社科2025zg": ["tests/eval/nopss/1_2025年国家社会科学基金重点项目立项名单_pdf.pdf",
                     "tests/eval/nopss/2_2025年国家社会科学基金一般项目立项名单_pdf.pdf"],
    "教育部2023": "tests/eval/moe2023",
    "教育部2024": "tests/eval/moe2024",
    "教育部2025": "tests/eval/moe",
}


def concentration(counts: list[int]) -> dict:
    total = sum(counts)
    if not total:
        return {}
    sh = [c / total for c in counts]
    hhi = sum(x * x for x in sh)
    return {"total": total, "units": len(counts),
            "cr5": round(sum(sh[:5]) * 100, 1),
            "cr10": round(sum(sh[:10]) * 100, 1),
            "cr20": round(sum(sh[:20]) * 100, 1),
            "hhi": round(hhi, 5), "eff_n": round(1 / hhi) if hhi else 0}


def run_one(name: str) -> int:
    from docviz.analyzers.roster_insight import build_roster_insights
    from docviz.config import Config
    from merge_docs import merge

    spec = SOURCES[name]
    if isinstance(spec, str):
        paths = sorted(str(p) for p in (ROOT / spec).glob("*.pdf"))
    else:
        paths = [str(ROOT / p) for p in spec]
    missing = [p for p in paths if not Path(p).exists()]
    if missing:
        print(f"缺 {len(missing)} 份文件：{missing[:2]}")
        return 1

    cfg = Config.load()
    data = merge(paths, cfg)
    if not data["groups"]:
        print("没读到表格"); return 1
    main_rs = data["groups"][0]["rs"]
    ins = build_roster_insights(None, [main_rs], cfg=cfg)

    type_col = next((c for c in main_rs.columns
                     if "项目类别" in c or c == "类别"), "")
    types = Counter(str(r.get(type_col, "")).strip()
                    for r in main_rs.rows) if type_col else Counter()

    rec = {
        "name": name, "files": len(paths),
        "rows_total": data["total"], "groups": len(data["groups"]),
        "main_rows": len(main_rs.rows),
        "columns": list(main_rs.columns),
        "type_col": type_col, "types": dict(types.most_common()),
        "school": ins.get("school") or {},
        "region": ins.get("region") or {},
        "disc": ins.get("disc_keywords") or [],
        "policy": (ins.get("policy_gap") or {}).get("directions") or [],
        "hot": (ins.get("hot") or {}).get("top") or [],
    }
    out = TMP / f"panel_{name}.json"
    out.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")

    sc = concentration([x["count"] for x in (rec["school"].get("all") or [])])
    rg = concentration([x["count"] for x in (rec["region"].get("regions") or [])])
    print(f"{name}: {rec['main_rows']:,} 条 / {len(rec['columns'])} 列 "
          f"/ 单位 {sc.get('units')} / 机构CR10 {sc.get('cr10')}% "
          f"/ 有效单位 {sc.get('eff_n')} / 区域CR10 {rg.get('cr10')}% "
          f"/ 有效省 {rg.get('eff_n')} / 类别 {dict(types.most_common(3))}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法：python _extract_panel.py <来源名>")
        print("可选：" + "、".join(SOURCES))
        sys.exit(2)
    sys.exit(run_one(sys.argv[1]))
