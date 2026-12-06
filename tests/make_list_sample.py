"""生成"名单型"测试文档：正文 + 一张立项名单表格。

这份样本模拟的是公众号那类分析报告的**原始素材**——
不是 Excel，而是一份普通文档。系统需要从这份文档里自己认出
"每行是一条记录、表头是维度"，再反推出分析视角。
"""

from __future__ import annotations

import random
from pathlib import Path

random.seed(20261022)

UNIV = [
    ("清华大学", "北京市", "教育部直属"), ("北京大学", "北京市", "教育部直属"),
    ("浙江大学", "浙江省", "教育部直属"), ("复旦大学", "上海市", "教育部直属"),
    ("南京大学", "江苏省", "教育部直属"), ("武汉大学", "湖北省", "教育部直属"),
    ("中山大学", "广东省", "教育部直属"), ("四川大学", "四川省", "教育部直属"),
    ("西安交通大学", "陕西省", "教育部直属"), ("哈尔滨工业大学", "黑龙江省", "工信部直属"),
    ("同济大学", "上海市", "教育部直属"), ("华东师范大学", "上海市", "教育部直属"),
    ("北京师范大学", "北京市", "教育部直属"), ("南开大学", "天津市", "教育部直属"),
    ("厦门大学", "福建省", "教育部直属"), ("山东大学", "山东省", "教育部直属"),
    ("中南大学", "湖南省", "教育部直属"), ("湖南大学", "湖南省", "教育部直属"),
    ("郑州大学", "河南省", "省部共建"), ("苏州大学", "江苏省", "省属重点"),
    ("上海大学", "上海市", "省部共建"), ("深圳大学", "广东省", "地方高校"),
    ("南京师范大学", "江苏省", "省属重点"), ("华中师范大学", "湖北省", "教育部直属"),
    ("西南大学", "重庆市", "教育部直属"), ("西北大学", "陕西省", "省属重点"),
    ("云南大学", "云南省", "省部共建"), ("广西大学", "广西壮族自治区", "地方高校"),
    ("新疆大学", "新疆维吾尔自治区", "省部共建"), ("内蒙古大学", "内蒙古自治区", "地方高校"),
]
DISC = ["工学", "理学", "医学", "管理学", "经济学", "文学", "教育学", "法学", "农学", "艺术学"]
# 让学科与类别呈现非均匀分布，便于检验"构成/集中度"视角是否被触发
DISC_W = [26, 18, 12, 11, 9, 7, 6, 5, 4, 2]
KIND = ["重点项目", "面上项目", "青年项目", "重点项目", "面上项目", "面上项目", "青年项目", "后期资助"]
TOPIC = ["人工智能", "碳中和", "生物医药", "数字经济", "乡村振兴", "智能制造", "公共卫生",
         "新材料", "集成电路", "文化传承", "教育公平", "能源转型"]


def main() -> None:
    rows = []
    n = 1
    year_plan = [(2021, 6), (2022, 9), (2023, 13), (2024, 18), (2025, 14)]
    for year, cnt in year_plan:
        for _ in range(cnt):
            u, prov, level = random.choice(UNIV)
            disc = random.choices(DISC, weights=DISC_W)[0]
            kind = random.choice(KIND)
            fund = {"重点项目": (180, 420), "面上项目": (45, 95),
                    "青年项目": (20, 48), "后期资助": (15, 35)}[kind]
            rows.append([
                str(n), f"{random.choice(TOPIC)}相关{random.choice(['机制','路径','体系','方法','效应'])}研究",
                u, prov, level, disc, kind,
                str(random.randint(*fund)), str(year),
            ])
            n += 1

    lines = [
        "# 2021—2025 年高校哲学社会科学研究项目立项名单（节选）",
        "",
        "## 一、名单说明",
        "",
        f"本批次共公布立项项目 {len(rows)} 项，覆盖 {len(set(r[2] for r in rows))} 所高校、"
        f"{len(set(r[3] for r in rows))} 个省级行政区、{len(set(r[5] for r in rows))} 个学科门类。"
        "名单按年度顺序排列，含项目类别、依托高校、所属省份、学科门类与资助经费。",
        "",
        "从近年趋势看，立项数量持续增长，2024 年达到峰值；工学、理学、医学三类合计占比超过半数，"
        "学科集中特征明显。东部省份在立项数量上保持领先，但中西部高校的增长速度更快。",
        "",
        "## 二、立项名单",
        "",
        "| 序号 | 项目名称 | 高校 | 省份 | 院校层级 | 学科门类 | 项目类别 | 经费(万元) | 年份 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        lines.append("| " + " | ".join(r) + " |")

    lines += [
        "",
        "## 三、初步观察",
        "",
        "工学类项目在 2024 年立项数量最多，其中清华大学与浙江大学合计获批 9 项；"
        "上海市在青年项目上的占比明显高于整体水平。经费方面，重点项目单笔资助普遍在 200 万元以上，"
        "青年项目多在 30 万元左右，两类项目资助强度差距接近 8 倍。",
        "",
        "教育部直属高校承担了大部分重点项目，地方高校以青年项目为主，"
        "这一结构在 2023 年之后更加明显。",
        "",
    ]
    out = Path(__file__).parent / "sample_list.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"已生成 {out}：{len(rows)} 条名单记录，{len(lines)} 行")

    _to_docx(lines, out.with_suffix(".docx"))
    _to_pdf(lines, out.with_suffix(".pdf"))


def _to_docx(lines: list[str], out: Path) -> None:
    from docx import Document

    doc = Document()
    table = None
    for ln in lines:
        s = ln.strip()
        if s.startswith("|"):
            cells = [c.strip() for c in s.strip("|").split("|")]
            if cells and all(set(c) <= set("-: ") for c in cells if c):
                continue
            if table is None:
                table = doc.add_table(rows=1, cols=len(cells))
                table.style = "Table Grid"
                for i, c in enumerate(cells):
                    table.rows[0].cells[i].text = c
                continue
            row = table.add_row()
            for i, c in enumerate(cells):
                if i < len(row.cells):
                    row.cells[i].text = c
            continue
        table = None
        if s.startswith("### "):
            doc.add_heading(s[4:], level=2)
        elif s.startswith("## "):
            doc.add_heading(s[3:], level=1)
        elif s.startswith("# "):
            doc.add_heading(s[2:], level=0)
        elif s:
            doc.add_paragraph(s)
    doc.save(str(out))
    print(f"已生成 {out}：Word 表格 {len(doc.tables[0].rows)} 行")


def _to_pdf(lines: list[str], out: Path) -> None:
    import fitz

    doc = fitz.open()
    page = doc.new_page(width=842, height=595)   # 横向，保证表格一行一条记录
    y = 46
    for ln in lines:
        s = ln.strip()
        if not s:
            y += 6
            continue
        size = 15 if s.startswith("# ") else (12 if s.startswith("## ") else 9)
        text = s.lstrip("#").strip()
        if y > 540:
            page = doc.new_page(width=842, height=595)
            y = 46
        page.insert_text((36, y), text, fontsize=size, fontname="china-s")
        y += size * 1.55 + 3
    doc.save(str(out))
    print(f"已生成 {out}：PDF {doc.page_count} 页")
    doc.close()


if __name__ == "__main__":
    main()
