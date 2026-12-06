"""生成 Excel 测试样本：把 Excel 最容易读错的几种形态都放进去。

刻意覆盖的六种形态（每一种都对应一个真实的读错方式）：

1. **表头上方的标题行**（`2026年半年度主要财务数据`）—— 当成表头就整列错名；
2. **`单位：万元`** —— 不继承的话，图里没有量纲，数值量级也无从判断；
3. **两行表头 + 横向合并**（`本报告期` 跨两列）—— 合并单元格只有左上角有值，
   不填充就会得到 `本报告期 / (空)` 两个列名；
4. **百分比单元格** —— Excel 存的是 0.1534，不乘 100 就写成 0.15%；
5. **空行分隔的两张表** —— 不切段，第二张表的表头会变成第一张表的数据行；
6. **纵向合并的类别列**（`华东地区` 跨 3 行）—— 不向下填充，第 2、3 行丢分类。

用法：
    python tests/make_xlsx_sample.py
产物：tests/sample_xlsx_financial.xlsx
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font


def build() -> Path:
    wb = Workbook()

    # ---------------------------------------------------------------- 表 1
    ws = wb.active
    ws.title = "主要财务数据"

    ws["A1"] = "星辰科技股份有限公司 2026 年半年度主要财务数据"
    ws["A1"].font = Font(bold=True, size=13)
    ws.merge_cells("A1:E1")
    ws["A1"].alignment = Alignment(horizontal="center")

    ws["A2"] = "单位：万元"

    # 两行表头：本报告期 / 上年同期 各跨两列
    ws["A3"] = "项目"
    ws["B3"] = "2026年1-6月"
    ws["D3"] = "2025年1-6月"
    ws["E3"] = "同比增减"
    ws.merge_cells("A3:A4")
    ws.merge_cells("B3:C3")
    ws.merge_cells("D3:D4")
    ws.merge_cells("E3:E4")
    ws["B4"] = "金额"
    ws["C4"] = "占比"
    for cell in ("B3", "D3", "E3", "A3"):
        ws[cell].font = Font(bold=True)

    rows = [
        ("营业收入", 218053.71, 0.615, 216323.91, 0.0080),
        ("营业成本", 198043.73, 0.559, 192965.18, 0.0263),
        ("销售费用", 14805.29, 0.042, 16648.69, -0.1107),
        ("管理费用", 3739.10, 0.011, 3612.57, 0.0350),
        ("研发投入", 62.90, 0.002, 58.10, 0.0826),
        ("净利润", 18422.36, 0.052, 17983.02, 0.0244),
    ]
    for i, (name, cur, share, prev, yoy) in enumerate(rows, start=5):
        ws[f"A{i}"] = name
        ws[f"B{i}"] = cur
        ws[f"C{i}"] = share
        ws[f"C{i}"].number_format = "0.0%"
        ws[f"D{i}"] = prev
        ws[f"E{i}"] = yoy
        ws[f"E{i}"].number_format = "0.00%"

    # 空行分隔 → 第二张表
    ws["A13"] = "分地区营业收入"
    ws["A13"].font = Font(bold=True)
    ws["A14"] = "地区"
    ws["B14"] = "营业收入"
    ws["C14"] = "占比"

    regions = [("华东地区", 98230.15, 0.450), ("华南地区", 64120.40, 0.294),
               ("华北地区", 32010.88, 0.147), ("西部地区", 23692.28, 0.109)]
    for i, (name, rev, share) in enumerate(regions, start=15):
        ws[f"A{i}"] = name
        ws[f"B{i}"] = rev
        ws[f"C{i}"] = share
        ws[f"C{i}"].number_format = "0.0%"
    # **先写值再合并**：合并区里除左上角外都是 MergedCell，写值会报
    # `'MergedCell' object attribute 'value' is read-only`。
    # 前两行合成"国内"、后两行合成"海外"，用来验证向下填充是否生效。
    ws["A15"] = "国内"
    ws.merge_cells("A15:A16")
    ws["A17"] = "海外"
    ws.merge_cells("A17:A18")

    # ---------------------------------------------------------------- 表 2
    ws2 = wb.create_sheet("研发项目清单")
    ws2["A1"] = "序号"
    ws2["B1"] = "项目名称"
    ws2["C1"] = "承担部门"
    ws2["D1"] = "立项日期"
    ws2["E1"] = "预算金额"
    ws2["F1"] = "是否结项"
    data2 = [
        (1, "新一代边缘推理芯片", "芯片研究院", dt.date(2025, 3, 12), 12800.0, False),
        (2, "多模态数据标注平台", "数据平台部", dt.date(2025, 5, 8), 4360.5, False),
        (3, "低功耗传感器模组", "硬件研发部", dt.date(2025, 7, 21), 2890.0, True),
        (4, "工业视觉缺陷检测", "算法中心", dt.date(2025, 9, 3), 5720.0, True),
        (5, "绿色数据中心改造", "基础设施部", dt.date(2026, 1, 15), 9600.0, False),
        (6, "客户服务大模型", "客户成功部", dt.date(2026, 2, 26), 3150.8, False),
        (7, "供应链碳足迹核算", "供应链中心", dt.date(2026, 4, 9), 1240.0, False),
        (8, "海外合规知识库", "法务部", dt.date(2026, 5, 30), 890.0, True),
    ]
    for i, row in enumerate(data2, start=2):
        for j, v in enumerate(row, start=1):
            ws2.cell(row=i, column=j, value=v)
            if j == 4:
                ws2.cell(row=i, column=j).number_format = "yyyy-mm-dd"

    out = Path(__file__).with_name("sample_xlsx_financial.xlsx")
    wb.save(out)
    return out


if __name__ == "__main__":
    p = build()
    print(f"已生成 {p}")
