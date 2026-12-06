"""把五个数据集导出成 CSV，供平台 Notebook 直接读取。

为什么单独一步：平台的案例是 Jupyter Notebook，代码要能真跑。
所以必须给出**行级数据**，不能只给聚合结果。

列名统一成一套（不同年份的原始列名不一样）：
    年度, 来源, 学科, 项目名称, 项目类别, 负责人, 单位, 批准号, 省份

省份在导出时就算好：Notebook 里再算一遍既慢又容易与正文口径不一致。
"""
from __future__ import annotations

import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

OUT = Path(__file__).with_name("数据集")
OUT.mkdir(exist_ok=True)

SOURCES = {
    "教育部2023": ("教育部人文社科", "tests/eval/moe2023", None),
    "教育部2024": ("教育部人文社科", "tests/eval/moe2024", None),
    "教育部2025": ("教育部人文社科", "tests/eval/moe", None),
    "国社科2023": ("国家社科基金", None,
                   ["现场演示/2023年国家社科基金年度项目立项名单.pdf"]),
    "国社科2025": ("国家社科基金", None,
                   ["tests/eval/nopss/1_2025年国家社会科学基金重点项目立项名单_pdf.pdf",
                    "tests/eval/nopss/2_2025年国家社会科学基金一般项目立项名单_pdf.pdf"]),
}

FIELDS = ["年度", "来源", "学科", "项目名称", "项目类别", "负责人", "单位", "批准号", "省份"]

# 原始列名 → 统一列名（按包含关系匹配，先匹配更具体的）
MAP = [
    ("学科", ("学科门类", "涉及学科", "学科")),
    ("项目名称", ("项目名称", "课题名称", "名称", "题目")),
    ("项目类别", ("项目类别", "类别")),
    ("负责人", ("申请人", "负责人", "主持人")),
    ("单位", ("学校名称", "责任单位", "单位")),
    ("批准号", ("项目批准号", "批准号")),
    ("序号", ("序号",)),
]


def pick(cols, cands):
    for c in cands:
        for real in cols:
            if real == c:
                return real
    for c in cands:
        for real in cols:
            if c in real:
                return real
    return ""


def run_one(name: str) -> int:
    from docviz.analyzers.roster_insight import _merge_affiliates, _province_of
    from docviz.config import Config
    from merge_docs import merge

    source, folder, files = SOURCES[name]
    if folder:
        paths = sorted(str(p) for p in (ROOT / folder).glob("*.pdf"))
    else:
        paths = [str(ROOT / p) for p in files]

    data = merge(paths, Config.load())
    if not data["groups"]:
        print(f"{name}: 没读到表格"); return 1

    rows = []
    for g in data["groups"]:
        rs = g["rs"]
        cols = list(rs.columns)
        m = {k: pick(cols, v) for k, v in MAP}
        for r in rs.rows:
            unit = _merge_affiliates(str(r.get(m["单位"], "")).strip())
            rows.append({
                "年度": name[-4:],
                "来源": source,
                "学科": str(r.get(m["学科"], "")).strip(),
                "项目名称": str(r.get(m["项目名称"], "")).strip(),
                "项目类别": str(r.get(m["项目类别"], "")).strip(),
                "负责人": str(r.get(m["负责人"], "")).strip(),
                "单位": unit,
                "批准号": str(r.get(m["批准号"], "")).strip(),
                "省份": _province_of(unit) if unit else "",
            })

    out = OUT / f"{name}.csv"
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)

    prov = sum(1 for r in rows if r["省份"])
    print(f"{name}: {len(rows):,} 行 → {out.name}（省份已识别 {prov:,}，"
          f"{prov / max(1, len(rows)) * 100:.1f}%）")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法：python _export_csv.py <来源名>")
        print("可选：" + "、".join(SOURCES))
        sys.exit(2)
    sys.exit(run_one(sys.argv[1]))
