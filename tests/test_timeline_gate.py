"""时期型视角（trend / growth）的准入闸门测试。

这三道闸门都是在真实盲测文档上"画出伪图 → 反推病根"之后加的，
所以每条都配一个**对照组**：闸门必须挡住该挡的，且不许顺手挡住真的。

  ① 名册判据（`_timeline_premise`）：主体与时期两条轴都近乎逐行唯一时，
     每行是一个独立个体，按时期聚合得到的是横截面，不是时间序列。
  ② 等宽桶判据（`_is_even_buckets`）：横轴是系统按位置切出来的等分区间时，
     **计数**型趋势是同义反复（分桶方式决定了各桶条数）。
  ③ 值域退化判据：≥80% 的时间点取同一个值时，曲线没有形状，
     首尾对比是在给一条直线编故事。

运行：python tests/test_timeline_gate.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docviz.planner.findings import _f_growth, _f_trend  # noqa: E402
from docviz.planner.records import RecordSet  # noqa: E402


def _rs(rows: list[dict], cols: list[str], source: str = "triples") -> RecordSet:
    return RecordSet(name="测试集", source=source, columns=cols, rows=rows)


# ---------------------------------------------------------------- 夹具

# 名册：24 个人，各一个出生年月，主体各不相同 —— 简历型公示的形状。
# 压缩成 6 行即可复现同样的结构。
ROSTER = _rs(
    [
        {"主体": "曹飞", "时期": "1975-11", "数值": 2.0},
        {"主体": "彭武学", "时期": "1969-05", "数值": 2.0},
        {"主体": "张奇华", "时期": "1971-02", "数值": 1.0},
        {"主体": "刘奇军", "时期": "1971-08", "数值": 1.0},
        {"主体": "吴晖", "时期": "1973-04", "数值": 3.0},
        {"主体": "丁诚", "时期": "1976-09", "数值": 1.0},
    ],
    ["主体", "时期", "数值"],
)

# 对照组：同一批对象被反复观测（"全市GDP"每年一条），时期有重复语义、
# 主体只有一个 —— 这是真正的时间序列。增速由 +50% 一路掉到 +2.4%，
# 正是"总量在涨、增速在退"的典型形状。
SERIES = _rs(
    [
        {"主体": "全市GDP", "时期": "2021", "数值": 100.0},
        {"主体": "全市GDP", "时期": "2022", "数值": 150.0},
        {"主体": "全市GDP", "时期": "2023", "数值": 190.0},
        {"主体": "全市GDP", "时期": "2024", "数值": 205.0},
        {"主体": "全市GDP", "时期": "2025", "数值": 210.0},
    ],
    ["主体", "时期", "数值"],
)

# 计数口径的对照：同一主体、逐年记录条数真的不同（不是每期 1 条 ——
# 那样画出来是一排 1，值域退化闸门会（正确地）挡掉）。
SERIES_COUNT = _rs(
    [{"主体": "信访件", "时期": y} for y, n in
     [("2021", 2), ("2022", 4), ("2023", 7), ("2024", 5), ("2025", 3)]
     for _ in range(n)],
    ["主体", "时期"],
)

# 对照组的另一种：主体各不相同，但**时期有重复**（同一年的多个项目）。
# 按年汇总投资额是有意义的，不能因为"主体唯一"就挡掉。
BY_YEAR = _rs(
    [
        {"主体": "项目甲", "时期": "2023", "数值": 5.0},
        {"主体": "项目乙", "时期": "2023", "数值": 3.0},
        {"主体": "项目丙", "时期": "2024", "数值": 9.0},
        {"主体": "项目丁", "时期": "2024", "数值": 4.0},
        {"主体": "项目戊", "时期": "2025", "数值": 12.0},
        {"主体": "项目己", "时期": "2025", "数值": 8.0},
        {"主体": "项目庚", "时期": "2026", "数值": 11.0},
        {"主体": "项目辛", "时期": "2026", "数值": 10.0},
    ],
    ["主体", "时期", "数值"],
)

# 等宽桶：横轴是位置十分位，每桶条数天然接近，计数趋势是同义反复。
# 每桶放 2 条，才能过"均值不可靠"那道样本门槛，测到的是桶形态而不是样本量。
BUCKETS = _rs(
    [
        {"进度": f"{i * 10}-{(i + 1) * 10}%", "情感分": v + d}
        for i, v in enumerate([0.2, 0.5, 0.8, 1.1, 1.4, 1.7, 2.0, 2.3, 2.6, 2.9])
        for d in (0.0, 0.1)
    ],
    ["进度", "情感分"],
    source="text-units",
)

# 值域退化：十个桶九个是 0，只有开头略正 —— 首尾差 -100% 只是首点造成的。
DEGENERATE = _rs(
    [
        {"进度": f"{i * 10}-{(i + 1) * 10}%", "情感分": v}
        for i, v in enumerate([0.19, 0, 0, 0, 0, 0, 0, 0, 0, 0])
    ],
    ["进度", "情感分"],
    source="text-units",
)

# 原文里真有的阶段（不是系统切的桶）：一期/二期/三期，各阶段条数不同，
# 计数趋势是有意义的"哪个阶段最密集"。
PHASES = _rs(
    [{"阶段": p, "数值": v}
     for p, n, v in [("一期", 2, 10.0), ("二期", 5, 20.0), ("三期", 3, 40.0)]
     for _ in range(n)],
    ["阶段", "数值"],
)

CASES: list[tuple[str, RecordSet, str, str | None, bool | None, bool | None]] = [
    # (说明, 记录集, 时期列, 度量列, trend 该不该出, growth 该不该出)
    # growth 只在有度量列时才会被调用，其余写 None 跳过。
    # ---- 名册：两条路都必须挡住
    ("名册 · 计数趋势", ROSTER, "时期", None, False, None),
    ("名册 · 数值增速", ROSTER, "时期", "数值", None, False),
    # ---- 对照组：真的时间序列必须放行
    ("同一主体逐年观测 · 计数", SERIES_COUNT, "时期", None, True, None),
    ("同一主体逐年观测 · 增速", SERIES, "时期", "数值", None, True),
    ("主体各异但年份重复 · 增速", BY_YEAR, "时期", "数值", None, True),
    # ---- 等宽桶：计数挡住，均值放行，增速两条都不行
    ("等宽桶 · 计数趋势", BUCKETS, "进度", None, False, None),
    ("等宽桶 · 均值趋势", BUCKETS, "进度", "情感分", True, None),
    ("等宽桶 · 增速", BUCKETS, "进度", "情感分", None, False),
    # ---- 值域退化：均值也不出
    ("值域退化 · 均值趋势", DEGENERATE, "进度", "情感分", False, None),
    # ---- 对照组：原文真有的阶段，计数趋势照常
    ("原文阶段 · 计数趋势", PHASES, "阶段", None, True, None),
]


def main() -> int:
    bad = 0
    print(f"{'用例':26s} {'trend':>6s} {'growth':>6s}  期望")
    for label, rs, tcol, vcol, want_tr, want_gr in CASES:
        tr = _f_trend(rs, tcol, vcol) is not None
        gr = (_f_growth(rs, tcol, vcol) is not None) if vcol else None
        ok = (want_tr is None or tr == want_tr) and (want_gr is None or gr == want_gr)
        if not ok:
            bad += 1
        print(f"{'ok ' if ok else 'FAIL':4s}{label:22s} "
              f"{('有图' if tr else '无图'):>6s} "
              f"{('—' if gr is None else ('有图' if gr else '无图')):>6s}  "
              f"{'—' if want_tr is None else ('应有图' if want_tr else '应无图')}"
              f" / {'—' if want_gr is None else ('应有图' if want_gr else '应无图')}")
    print()
    if bad:
        print(f"✗ {bad} 个用例不符合预期")
        return 1
    print(f"✓ {len(CASES)} 个用例全部符合预期：闸门挡住了该挡的，也没误伤真的")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
