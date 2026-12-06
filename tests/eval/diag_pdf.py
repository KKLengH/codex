"""PDF 表格链路诊断：找出"12.5 万字只抽出 130 条事实"丢在哪一层。

三层各打一个数：
  ① PyMuPDF 的 `find_tables` 一共认出多少张表；
  ② 其中多少张被提取器的过滤条件丢掉（太小 / 太稀疏）；
  ③ 最终 `model.tables` 有几张、能摊出多少条事实。

不修任何东西，只报数。判据全部来自 `docviz/extractors/pdf.py` 的现行代码。

用法：
    python tests/eval/diag_pdf.py tests/eval/fresh2/pdf_300937.pdf
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from docviz.config import Config          # noqa: E402
from docviz.extractors import extract_file  # noqa: E402
from docviz.extractors.pdf import _mupdf    # noqa: E402


def main() -> int:
    path = sys.argv[1] if len(sys.argv) > 1 else "tests/eval/fresh2/pdf_300937.pdf"
    mupdf = _mupdf()
    if mupdf is None:
        print("PyMuPDF 不可用")
        return 1

    doc = mupdf.open(path)
    total = doc.page_count
    print(f"文件：{path}")
    print(f"页数：{total}")

    raw_found = 0          # find_tables 认出多少
    passed = 0             # 通过过滤条件的
    dropped_small = 0      # 太小（<5 行 或 <4 列）
    dropped_sparse = 0     # 填充率 <50%
    sizes: list[tuple[int, int]] = []
    samples: list[list[list[str]]] = []

    for pno in range(min(total, 60)):
        page = doc.load_page(pno)
        try:
            found = list(page.find_tables() or [])
            if not found:
                found = list(page.find_tables(strategy="text") or [])
        except Exception as exc:
            print(f"  第 {pno+1} 页 find_tables 失败：{type(exc).__name__}")
            continue
        for tb in found:
            raw_found += 1
            grid = tb.extract()
            if not grid:
                continue
            rows, cols = len(grid), len(grid[0]) if grid else 0
            if rows < 5 or cols < 4:
                dropped_small += 1
                continue
            fill = sum(1 for r in grid for c in r if str(c or "").strip())
            if fill < 0.5 * (rows * cols):
                dropped_sparse += 1
                continue
            passed += 1
            sizes.append((rows, cols))
            if len(samples) < 3:
                samples.append([[str(c or "")[:14] for c in r] for r in grid[:4]])
    doc.close()

    print(f"\n① find_tables 认出表格：{raw_found} 张（前 60 页）")
    print(f"   被「<5 行 或 <4 列」丢掉：{dropped_small}")
    print(f"   被「填充率 <50%」丢掉：{dropped_sparse}")
    print(f"   通过过滤：{passed}")
    if sizes:
        print(f"   尺寸分布（前 8）：{sizes[:8]}")

    cfg = Config.load()
    m = extract_file(path, cfg)
    print(f"\n② 提取器最终交给规划层的表格：{len(m.tables or [])} 张")
    print(f"   正文文本：{len(m.text()):,} 字")

    if samples:
        print("\n③ 样例表格（前 4 行，每格截 14 字）：")
        for i, g in enumerate(samples):
            print(f"   -- 表 {i+1} --")
            for row in g:
                print("     ", " | ".join(row))

    return 0


if __name__ == "__main__":
    sys.exit(main())
