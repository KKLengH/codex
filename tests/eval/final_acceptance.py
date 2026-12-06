"""完整验收：7 份文档跑一遍，记录是否有报错或异常行为。

覆盖四种形态：
  · 叙事式（人民网 4 份，未参与开发）
  · 条款式（劳动合同示范文本，未参与开发）
  · 结构化（186 页半年报，参与过开发，作为回归对照）
  · 扫描件（图片型 PDF，本轮新增能力）

判据不是"分数多高"，是**有没有报错、有没有异常行为**：
  · 零未捕获异常
  · 每份都有可读的画像（what_it_is 非空）
  · 覆盖度判定与实际相符（有数据 → good，没数据 → poor）
  · 警告信息不自相矛盾
"""

from __future__ import annotations

import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from docviz.config import Config            # noqa: E402
from docviz.pipeline import analyze_file    # noqa: E402

DOCS = [
    ("叙事·时政", "tests/eval/fresh3/c1024_40806006.md"),
    ("叙事·经济", "tests/eval/fresh3/c1004_40818202.md"),
    ("叙事·科技", "tests/eval/fresh3/c1004_40820814.md"),
    ("叙事·社会", "tests/eval/fresh3/c1008_40821476.md"),
    ("条款·合同", "tests/eval/fresh3/labor_contract.md"),
    ("结构化·财报", "tests/eval/fresh2/pdf_300937.pdf"),
    ("扫描件·图片PDF", "tests/eval/scanned_sample.pdf"),
    # Excel：多行表头 / 合并单元格 / 百分比 / 单位行 / 同表多段，一次全覆盖
    ("表格·Excel", "tests/sample_xlsx_financial.xlsx"),
    # CSV：标题行 + 表头 + 名单型数据
    ("表格·CSV", "tests/sample_csv_roster.csv"),
]


def main() -> int:
    cfg = Config.load()
    rows: list[str] = []
    fails = 0
    for label, path in DOCS:
        if not Path(path).exists():
            print(f"[跳过] {path} 不存在")
            continue
        t0 = time.perf_counter()
        try:
            m, res = analyze_file(path, cfg)
        except Exception as exc:
            fails += 1
            rows.append(f"| {label} | **崩溃** | — | — | — | — | `{type(exc).__name__}: {exc}` |")
            print(f"[崩溃] {label}: {exc}")
            traceback.print_exc()
            continue
        dt = time.perf_counter() - t0
        c = res["coverage"]
        pr = res.get("profile") or {}
        errs = res.get("errors") or []
        # **警告在 `m.warnings`，不在 `m.meta["warnings"]`**。
        # 读错字段会让"有警告"显示成"0 警告"，掩盖真实问题（这次踩过）。
        warns = getattr(m, "warnings", None) or []
        els = pr.get("key_elements") or []
        rows.append(
            f"| {label} | {c['level']} | {c['facts']} | {res['chart_plan']['count']} | "
            f"{len(els)} | {len(errs)} | {dt:.0f}s |"
        )
        print(f"[OK] {label:16s} {dt:5.0f}s 覆盖={c['level']:4s} "
              f"事实={c['facts']:4d} 图={res['chart_plan']['count']:2d} "
              f"要素={len(els)} 错误={len(errs)} 警告={len(warns)}")
        if pr.get("what_it_is"):
            print(f"     → {pr['what_it_is'][:60]}")
        if errs:
            print(f"     ! errors: {errs[:1]}")
        if warns:
            print(f"     ! warnings: {warns[:2]}")

    print("\n| 文档 | 覆盖度 | 事实 | 图 | 要素 | 错误 | 耗时 |")
    print("|---|---|---:|---:|---:|---:|---|")
    for r in rows:
        print(r)
    print(f"\n崩溃数 = {fails}")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
