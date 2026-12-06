"""构成图的高基数折叠自检：超过 14 类时出「前 8 名 + 其他」，不是直接不出图。

背景：原来 `_f_composition` 里 `len(sums) > _MAX_CATEGORIES` 就 `return None`，
于是 26 所高校的名单**没有占比图** —— 读者想问的"某所高校占资助总额多少"
永远得不到回答。现在折叠成 9 片（8 + 其他）。

带**对照组**：14 类以内必须原样出图，不许被折叠。

    python tests/test_composition_topn.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docviz.planner import findings as F          # noqa: E402
from docviz.planner.records import RecordSet      # noqa: E402

_OK = 0
_BAD = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global _OK, _BAD
    if cond:
        _OK += 1
        print(f"  ok   {name}")
    else:
        _BAD += 1
        print(f"  FAIL {name}  {detail}")


def _rs(pairs: list[tuple[str, float]]) -> RecordSet:
    rows = [{"名称": k, "金额": v} for k, v in pairs]
    return RecordSet(
        name="测试表", source="table",
        columns=["名称", "金额"], rows=rows,
        types={"名称": "category", "金额": "numeric"},
    )


def test_fold() -> None:
    print("\n[1] 26 类：折叠成前 8 + 其他")
    # 用真实形态：头部几个大值、长尾很多小值（均匀分布会被显著性门槛挡住，
    # 那不是本测试要验的东西）
    head = [1000, 800, 500, 300, 200, 150, 120, 100]
    tail = [40 - i for i in range(18)]
    pairs = [(f"单位{i:02d}", float(v)) for i, v in enumerate(head + tail)]
    f = F._f_composition(_rs(pairs), "名称", "金额")
    check("出图（不是 None）", f is not None)
    if not f:
        return
    cats = f.chart["categories"]
    check("9 片（8 + 其他）", len(cats) == 9, str(len(cats)))
    check("「其他」在最后", cats[-1].startswith("其他（"), cats[-1])
    check("「其他」标明了几类", "18 类" in cats[-1], cats[-1])
    check("首位是真实类目而不是「其他」",
          cats[0] == "单位00", cats[0])
    check("结论里的首位是真实类目",
          "单位00" in f.claim and "其他" not in f.claim.split("。")[0],
          f.claim[:60])
    check("结论里说明了折叠", "折叠为前 8 名" in f.claim, f.claim[-40:])
    check("口径里说明了折叠", "合并为「其他」" in f.basis, f.basis)


def test_control() -> None:
    print("\n[2] 对照组：14 类以内不许折叠")
    vals = [1000, 600, 400, 260, 180, 120, 90, 70, 55, 40, 30, 20]
    pairs = [(f"类目{i:02d}", float(v)) for i, v in enumerate(vals)]
    f = F._f_composition(_rs(pairs), "名称", "金额")
    check("出图", f is not None)
    if not f:
        return
    check("12 片，没有「其他」", len(f.chart["categories"]) == 12,
          str(len(f.chart["categories"])))
    check("没有折叠说明", "折叠" not in f.claim, f.claim[-30:])
    check("口径干净", "其他" not in f.basis, f.basis)


def test_share_sum() -> None:
    print("\n[3] 折叠后占比仍然合计 100%")
    vals = [900, 700, 500, 300, 200, 150, 120, 100] + [30 - i for i in range(22)]
    pairs = [(f"单位{i:02d}", float(v)) for i, v in enumerate(vals)]
    f = F._f_composition(_rs(pairs), "名称", "金额")
    if not f:
        check("出图", False)
        return
    total = sum(f.chart["series"][0]["data"])
    # data 是四舍五入后的值，允许 1 以内误差
    raw = sum(v for _, v in pairs)
    check("各片合计等于总额", abs(total - raw) <= 1.0, f"{total} vs {raw}")
    rows = f.table["rows"]
    share = sum(r[2] for r in rows)
    check("表格占比合计 ≈100%", abs(share - 100) <= 0.5, str(round(share, 2)))


def test_too_few() -> None:
    print("\n[4] 少于 3 类仍然不出图")
    f = F._f_composition(_rs([("甲", 10.0), ("乙", 20.0)]), "名称", "金额")
    check("2 类不出构成图", f is None)


def main() -> int:
    test_fold()
    test_control()
    test_share_sum()
    test_too_few()
    print(f"\n{_OK} 通过 / {_BAD} 失败")
    return 1 if _BAD else 0


if __name__ == "__main__":
    raise SystemExit(main())
