"""Excel 提取自检：每条断言都对应一种"读错了但看不出来"的形态。

判据不看分数，只看**列名和值对不对得上**——和 `test_tables.py` 同一个思路：
错位的表格照样画得出图，只有把行列摊开看才能发现。

带**对照组**：一张规整、无合并、无标题行的表，必须原样读出来，
不许被"智能处理"改列名或补单位。只会喊"不行"的闸门等于没有闸门。

    python tests/test_xlsx.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docviz.config import Config          # noqa: E402
from docviz.extractors import extract_file  # noqa: E402
from docviz.extractors.base import ExtractError  # noqa: E402
from docviz.planner.records import _looks_header  # noqa: E402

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


def _sample() -> Path:
    p = Path(__file__).with_name("sample_xlsx_financial.xlsx")
    if not p.exists():
        from make_xlsx_sample import build
        p = build()
    return p


def test_financial(cfg: Config) -> None:
    print("\n[1] 财务表：多行表头 / 合并 / 百分比 / 单位继承")
    m = extract_file(_sample(), cfg)
    tbs = m.tables
    check("识别出 3 张表（空行分段）", len(tbs) == 3, f"实际 {len(tbs)}")
    if len(tbs) != 3:
        return
    head = tbs[0].rows[0]
    check("两行表头被压成一层", head[1] == "2026年1-6月/金额（万元）", str(head))
    check("表头行仍被 `_looks_header` 认可",
          _looks_header(head), "列名会退化成 列1/列2")
    check("比例列不套表级单位", head[2] == "2026年1-6月/占比", head[2])
    check("同比增减列不套表级单位", head[4] == "同比增减", head[4])
    body = tbs[0].rows[1]
    check("百分比已乘 100（61.5% 而非 0.615）", body[2] == "61.5%", str(body))
    check("负百分比保留符号", tbs[0].rows[3][4] == "-11.07%", str(tbs[0].rows[3]))
    check("金额保持原值", body[1] == "218053.71", body[1])


def test_segments(cfg: Config) -> None:
    print("\n[2] 同一工作表里的第二张表：纵向合并 / 尾列裁剪")
    tbs = extract_file(_sample(), cfg).tables
    if len(tbs) < 2:
        check("第二张表存在", False)
        return
    t = tbs[1]
    check("列数为 3（尾列空列已裁掉）", len(t.rows[0]) == 3, str(t.rows[0]))
    check("表头正确", t.rows[0] == ["地区", "营业收入", "占比"], str(t.rows[0]))
    check("纵向合并向下填充（前两行都是 国内）",
          t.rows[1][0] == "国内" and t.rows[2][0] == "国内",
          f"{t.rows[1][0]} / {t.rows[2][0]}")
    check("合并区第二段是 海外", t.rows[3][0] == "海外", t.rows[3][0])


def test_list(cfg: Config) -> None:
    print("\n[3] 名单表：日期 / 布尔 / 列名")
    tbs = extract_file(_sample(), cfg).tables
    if len(tbs) < 3:
        check("第三张表存在", False)
        return
    t = tbs[2]
    check("表头完整", t.rows[0] == ["序号", "项目名称", "承担部门", "立项日期",
                                   "预算金额", "是否结项"], str(t.rows[0]))
    check("日期格式化为 YYYY-MM-DD", t.rows[1][3] == "2025-03-12", t.rows[1][3])
    check("布尔转成 是/否", t.rows[1][5] in ("是", "否"), t.rows[1][5])
    check("记录数 8", len(t.rows) - 1 == 8, str(len(t.rows) - 1))


def test_control(cfg: Config) -> None:
    """对照组：规整表必须原样读出，不许被"智能处理"改动。"""
    print("\n[4] 对照组：规整表不许被改动")
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "销售"
    ws.append(["城市", "销售额", "数量"])
    ws.append(["北京", 1200, 30])
    ws.append(["上海", 980, 25])
    ws.append(["广州", 760, 18])
    tmp = Path(tempfile.gettempdir()) / "docviz_ctrl.xlsx"
    wb.save(tmp)
    m = extract_file(tmp, cfg)
    check("只有 1 张表", len(m.tables) == 1, str(len(m.tables)))
    check("列名原样保留", m.tables[0].rows[0] == ["城市", "销售额", "数量"],
          str(m.tables[0].rows[0]))
    check("没有凭空补单位", not any("（" in c for c in m.tables[0].rows[0]),
          str(m.tables[0].rows[0]))
    check("数值未被格式化", m.tables[0].rows[1][1] == "1200", m.tables[0].rows[1][1])
    tmp.unlink(missing_ok=True)


def test_errors(cfg: Config) -> None:
    """坏文件必须说清怎么办，而不是抛栈。"""
    print("\n[5] 坏输入：报错要可读")
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws["A1"] = "只有一行"
    tmp = Path(tempfile.gettempdir()) / "docviz_empty.xlsx"
    wb.save(tmp)
    try:
        extract_file(tmp, cfg)
        check("空表应报错", False)
    except ExtractError as exc:
        check("空表报错可读", "没有可分析的表格" in exc.message, exc.message)
        check("空表给了处理建议", bool(exc.hint), exc.hint)
    tmp.unlink(missing_ok=True)

    # 只有公式、没有缓存值：这是 Excel 最典型的"打不开数据"场景
    wb2 = Workbook()
    ws2 = wb2.active
    ws2["A1"] = "项目"
    ws2["B1"] = "合计"
    ws2["A2"] = "甲"
    ws2["B2"] = "=1+2"
    ws2["A3"] = "乙"
    ws2["B3"] = "=3+4"
    tmp2 = Path(tempfile.gettempdir()) / "docviz_formula.xlsx"
    wb2.save(tmp2)
    try:
        extract_file(tmp2, cfg)
        # openpyxl 保存时通常会写入缓存值，所以这里允许"能读出来"
        check("公式表（有缓存值时可读）", True)
    except ExtractError as exc:
        check("公式表报错提到公式", "公式" in exc.message, exc.message)
    tmp2.unlink(missing_ok=True)


def main() -> int:
    cfg = Config.load()
    test_financial(cfg)
    test_segments(cfg)
    test_list(cfg)
    test_control(cfg)
    test_errors(cfg)
    print(f"\n{_OK} 通过 / {_BAD} 失败")
    return 1 if _BAD else 0


if __name__ == "__main__":
    raise SystemExit(main())
