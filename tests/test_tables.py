"""表格解析夹具测试：锁住"列名与内容必须对齐"。

**为什么要有这个文件**

第四批盲测里最贵的一个 bug 是静默的：Markdown 表格的空单元格被
`if c.strip()` 过滤掉 → 合并单元格那几行少一格 → `_from_tables` 按表头宽度
把空格补到**末尾** → 整行左移一格。结果：

* 42 行记录一条不少；
* 13 张图全部正常绘制（图表用的是错的列名，但画得出来）；
* 忠实性 1.00（每个数都真的在原文里）；
* 报告肉眼扫一遍，看不出任何异常。

唯一的外部表现是"主体得分 0.00"。也就是说，**如果不是恰好有一份 gold 带
rowspan 表，这个 bug 会一直活在产品里**。

所以这里的断言不看分数，只看一件事：**每一列装的东西，像不像这一列的名字。**
`序号` 列里出现「丈夫」= 错位；`姓名` 列里出现「332524********3810」= 错位。

跑法：
    D:/workbuddy-agent/venvs/docviz/Scripts/python.exe tests/test_tables.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from docviz.config import Config                              # noqa: E402
from docviz.extractors import extract_file                     # noqa: E402
from docviz.planner import build_recordsets                    # noqa: E402

FIXTURES = ROOT / "tests" / "tables"

# 列的"内容形态"判据。只写**必需的**那几列，没列的列不检查（避免过度约束）。
#   num  : 允许空，非空必须是纯数字（可带千分位/百分号）
#   cjk  : 允许空，非空必须含汉字
#   id   : 允许空，非空必须是数字或"数字开头"的编号
_NUM = re.compile(r"^[+-]?\d[\d,]*(?:\.\d+)?%?$")
_CJK = re.compile(r"[\u4e00-\u9fff]")


def _kind_ok(kind: str, v: str) -> bool:
    v = (v or "").strip()
    if not v:
        return True
    if kind == "num":
        return bool(_NUM.match(v))
    if kind == "cjk":
        return bool(_CJK.search(v))
    return True


CASES: list[tuple[str, dict[str, str], bool]] = [
    # (夹具文件, 列 → 形态, 是否应当触发结构自检)
    ("rowspan_leading.md", {"序号": "num", "关系": "cjk", "姓名": "cjk", "人口": "num"}, False),
    ("empty_middle.md",    {"城市": "cjk", "2025": "num", "2026": "num", "备注": "cjk"}, False),
    ("trailing_empty.md",  {"项目": "cjk", "数量": "num", "单价": "num"}, False),
    ("empty_header_cell.md", {"序号": "num", "姓名": "cjk", "金额": "num"}, False),
    # 行宽不一致：必须**报警**，且补齐后仍然对齐
    ("ragged_row.md",      {"指标": "cjk", "一季度": "num", "二季度": "num"}, True),
    # 对照组：规整表不许报警
    ("plain.md",           {"月份": "cjk", "产量": "num", "销量": "num"}, False),
]


def _table_sets(path: Path) -> list:
    model = extract_file(str(path), Config.load())
    cfg = Config.load()
    return [rs for rs in build_recordsets(model, {}, None, cfg) if rs.source == "table"]


def main() -> int:
    fails: list[str] = []
    for fname, kinds, want_warn in CASES:
        path = FIXTURES / fname
        if not path.exists():
            fails.append(f"{fname}: 夹具不存在")
            continue
        sets = _table_sets(path)
        if not sets:
            fails.append(f"{fname}: 没有还原出任何表格记录集（表格被整张丢掉）")
            continue
        rs = max(sets, key=lambda x: len(x.rows))

        # ① 列名齐全：缺列说明表头被截断
        for col in kinds:
            if col not in rs.columns:
                fails.append(f"{fname}: 缺列「{col}」，实际列 {rs.columns}")
        # ② 列内容形态：错位会在这里现形
        for col, kind in kinds.items():
            if col not in rs.columns:
                continue
            bad = [str(r.get(col, "")) for r in rs.rows
                   if not _kind_ok(kind, str(r.get(col, "")))]
            if bad:
                fails.append(f"{fname}: 「{col}」列装了不像 {kind} 的值 {bad[:3]} → 列错位")
        # ③ 结构自检标记
        got_warn = bool(getattr(rs, "warn", ""))
        if got_warn != want_warn:
            fails.append(f"{fname}: 结构自检标记应为 {want_warn}，实际 {got_warn}"
                         f"（warn={getattr(rs, 'warn', '')!r}）")
        print(f"  {'ok ' if not any(f.startswith(fname) for f in fails) else 'FAIL'} "
              f"{fname:22s} 行={len(rs.rows):2d} 列={len(rs.columns)} "
              f"warn={got_warn}")

    print()
    if fails:
        print(f"✗ {len(fails)} 项不通过：")
        for f in fails:
            print("  -", f)
        return 1
    print(f"✓ {len(CASES)} 个夹具全部通过：列名与内容对齐，结构自检按预期触发")
    return 0


if __name__ == "__main__":
    sys.exit(main())
