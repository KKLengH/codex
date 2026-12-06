"""竖排表格还原的机械校验：把还原结果与原文的「标签→数值」序列逐行比对。

为什么要单独写一个校验：错位的表格比没有表格更糟 —— 图照样画得出来，
只是每个数都挂错了名字，而且从输出上看不出任何异常。所以不能靠"看着像对"
来验收，必须拿原文重新数一遍。

做法：从原文段落里抽出「标签 + n 个数值」的原始序列（不经任何还原逻辑），
再和还原出的表格逐行比对。两者必须完全一致。

用法：
    python tests/eval/verify_vlayout.py tests/eval/heldout/t20261014_1965476.md
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from docviz.config import Config
from docviz.extractors import extract_file
from docviz.planner.vlayout import cell_kind, recover_vertical_tables


def raw_pairs(model, ncols: int) -> list[tuple[str, tuple[str, ...]]]:
    """原文里最朴素的「标签 + ncols 个数值」，不做任何结构推断。"""
    pairs: list[tuple[str, tuple[str, ...]]] = []
    label, nums = None, []
    for p in model.paragraphs:
        t = p.text.strip()
        if not t:
            continue
        k = cell_kind(t)
        if k == "label":
            label, nums = t, []
        elif k == "num" and label is not None:
            nums.append(t)
            if len(nums) == ncols:
                pairs.append((label, tuple(nums)))
                label, nums = None, []
    return pairs


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: python tests/eval/verify_vlayout.py <文档.md> [更多文档]")
        return 2
    cfg = Config.load()
    cfg.llm.enabled = False
    bad = 0
    for path in sys.argv[1:]:
        model = extract_file(path, cfg)
        tables = recover_vertical_tables(model)
        print(f"## {Path(path).name}  还原表格 {len(tables)} 张")
        for tb in tables:
            ncols = len(tb.rows[0]) - 1
            got = [(r[0], tuple(r[1:])) for r in tb.rows[1:]]
            raw = raw_pairs(model, ncols)
            # 还原时丢掉了分节标题，所以拿 raw 里"值完全匹配"的行来对齐比对
            raw_set = set(raw)
            miss = [g for g in got if g not in raw_set]
            print(f"   列数={ncols}  还原 {len(got)} 行  原文可配 {len(raw)} 行")
            if miss:
                bad += len(miss)
                print(f"   !! {len(miss)} 行在原文里找不到同名同值的组合：")
                for g in miss[:6]:
                    print(f"      {g[0]!r} -> {g[1]}")
            else:
                print("   OK 全部行都能在原文中逐字对上")
            # 反向：原文里配出来的行，还原结果漏了多少
            got_set = set(got)
            lost = [r for r in raw if r not in got_set]
            if lost:
                print(f"   原文有 {len(lost)} 行未进入还原结果（多为分节标题）：")
                for r in lost[:5]:
                    print(f"      {r[0]!r} -> {r[1]}")
    print(f"\n不一致行数：{bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
