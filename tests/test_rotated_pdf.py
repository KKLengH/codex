"""旋转页面的表格提取（真实样本）。

## 为什么必须单独锁一条

2025 年度教育部立项名单 6 份 PDF，**全部 rotation=90**（横向排版）。
修复前的行为不是报错，是**静默返回 0 张表**：

    `get_text("words")` 返回**未旋转**的 mediabox 坐标（y 到 795），
    `find_tables()` 返回**旋转后**的显示坐标（页高 595）。
    `_grid_from_words` 按坐标填格 → 每个词都落在格子外 →
    整张表全空 → `len(grid[0]) < 4` 判定"误识别"直接 continue。

后果：3,266 条真实的立项记录一条都进不来，而报告只说"覆盖度 poor"。
**用户不会知道是坐标错了，只会以为这份 PDF 读不了。**

修复：取到 words 后先过 `page.rotation_matrix`，让两套坐标对齐。

## 为什么用真实文件而不是自己造

第一版夹具用 `page.set_rotation(90)` 造样本，**造出来的形态和真实文件不同**：
自造样本的 `find_tables` 把表格识别成 4 行 7 列（列行颠倒），
而真实文件的 `find_tables` 识别正确（7 列 15 行）——
"竖版内容 + 设旋转" 和 "横向内容 + 存旋转" 在 PyMuPDF 里不是一回事。

**自己造的样本只能验证自己想象的 bug。** 所以从真实文件截 2 页存成
`tests/fixtures/rotated_table.pdf`（92 KB）。

## 已知边界

`rotation=180` 的文档没测（真实语料里一份都没有）。理论上 180° 会让
行序颠倒，需要额外反转；**没有样本就不写这段代码**——判据不可靠就不留。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docviz.config import Config
from docviz.extractors import extract_file

SAMPLE = Path(__file__).resolve().parent / "fixtures" / "rotated_table.pdf"
PASS = FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}  {detail}")


def main() -> int:
    if not SAMPLE.exists():
        print(f"缺少样本：{SAMPLE}")
        print("重新生成：从 tests/eval/moe/ 里任一 PDF 截前 1–2 页另存即可")
        return 1

    cfg = Config.load()
    # 关掉模型：这条夹具只验坐标，不验语义
    cfg.llm.table_resolve = False
    cfg.llm.extract_resolve = False
    cfg.llm.profile_resolve = False

    print("旋转页面表格提取（rotation=90 真实样本）")
    m = extract_file(SAMPLE, cfg)
    tables = m.tables or []

    check("能提取到表格", len(tables) >= 1, f"实际 {len(tables)} 张")
    if not tables:
        print(f"\n{PASS} 通过 / {FAIL} 失败")
        return 1

    tb = tables[0]
    head = [str(c).strip() for c in tb.rows[0]]
    check("表头逐字正确", head[:3] == ["序号", "学科门类", "项目名称"],
          f"实际 {head[:3]}")
    check("列数正确（7 列）", len(head) == 7, f"实际 {len(head)} 列")
    check("行数合理（≥10）", len(tb.rows) >= 10, f"实际 {len(tb.rows)} 行")

    # 绝大部分格子该有值 —— 空就说明词落到了格子外（修复前的症状是**全空**）。
    # 这里不断言"零空格"：这份原文本身就有 2 行的学科名被印进了项目名里
    # （`民族学与文化学新疆各民族交往…`），属于**原文列错位**，
    # 由规划层的 `_repair_shifted_column` 修，不在提取层的职责里。
    # 提取层要保证的是"坐标对齐、词没丢"。
    body = tb.rows[1:]
    total = sum(1 for r in body for c in r[:5])
    empties = sum(1 for r in body for c in r[:5] if not str(c).strip())
    check("前 5 列填充率 ≥95%",
          total and empties <= total * 0.05, f"{empties}/{total} 个空格")

    # 批准号列必须是编号形态，不能是粘连的单位名
    codes = [str(r[4]).strip() for r in body[:5]]
    check("批准号列是编号形态",
          all(c.startswith("25") and len(c) >= 10 for c in codes), f"实际 {codes}")

    print(f"\n{PASS} 通过 / {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
