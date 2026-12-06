"""中文数字 / 期限通道夹具测试。

**为什么单独立一个文件**

中文数字的难点不在"十五 → 15"，在**别把冠词、年号、日期当成数量**。
这几类误伤在真实文档里都是成片出现的，而误伤比漏抽更糟：漏抽用户看得出来，
误伤会悄悄污染指标列，最后画出一张"数量(年)分布"的假图。

所以这里两类用例都要有：**该认出来的**（期限、倍数、金额）和
**一根汗毛都不许动的**（一个重要的信号 / 元鼎六年 / 三月三日 / 一九九八年）。

跑法：
    D:/workbuddy-agent/venvs/docviz/Scripts/python.exe tests/test_cnnum.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from docviz.nlp.units import (CN_NUM_RE, DUR_RE, cn2num,  # noqa: E402
                              cn_parse, dur_parse)

# (原文, 上文标签, 期望命中的 (数值, 单位) 列表)  —— 期望为空表示"不许抽"
CASES: list[tuple[str, str, list[tuple[float, str]]]] = [
    # ---- 该认出来的：期限（中文数字）
    ("可以在答复期满后十五个工作日内向同级政府采购监督管理部门投诉。", "",
     [(15.0, "个工作日")]),
    ("公示期五个工作日", "", [(5.0, "个工作日")]),
    ("合同履约期限：三年。", "", [(3.0, "年")]),
    ("不少于三十日", "", [(30.0, "日")]),
    ("三个月内完成整改", "", [(3.0, "个月")]),
    # ---- 该认出来的：倍数 / 金额 / 计数
    ("产量提高了三倍", "", [(3.0, "倍")]),
    ("预算五千万元", "", [(50000000.0, "元")]),
    ("共十五个项目，三家机构参与", "", [(15.0, "个项目"), (3.0, "家")]),
    # ---- 该认出来的：阿拉伯数字的期限（靠上下文判据放行）
    ("乙方应在30日内付款", "", [(30.0, "日")]),
    ("30日", "合同履行期限：", [(30.0, "日")]),          # 标签在上、值在下
    # ---- 一根汗毛都不许动
    ("这是一个重要的信号，说明了一个趋势。", "", []),      # 冠词
    ("一次性支付全部费用", "", []),                        # 一次 = 副词
    ("第一中标候选人", "", []),                            # 序数
    ("十四五规划提出新要求", "", []),                      # 规划名
    ("一九九八年撤县设市", "", []),                        # 逐位纪年
    ("二零二六年五月发布", "", []),                        # 逐位纪年
    ("三月三日召开会议", "", []),                          # 日期
    ("元鼎六年（前111年）设置敦煌郡", "", []),             # 年号纪年
    ("前秦二年（366年）始开凿莫高窟", "", []),             # 年号纪年
    ("2026年5月18日发布", "", []),                         # 公元日期
]


def _hits(sent: str, ctx: str) -> list[tuple[float, str]]:
    out: list[tuple[float, str]] = []
    for m in CN_NUM_RE.finditer(sent):
        v, u = cn_parse(m, sent)
        if v is not None:
            out.append((v, u))
    for m in DUR_RE.finditer(sent):
        v, u = dur_parse(m, sent, ctx)
        if v is not None:
            out.append((v, u))
    return sorted(out)


def main() -> int:
    fails = []
    for sent, ctx, want in CASES:
        got = _hits(sent, ctx)
        want_s = sorted(want)
        ok = got == want_s
        tag = "ok  " if ok else "FAIL"
        print(f"  {tag} {sent[:30]:32s} -> {got}")
        if not ok:
            fails.append(f"{sent!r}（上文 {ctx!r}）期望 {want_s}，实际 {got}")

    # cn2num 的基本换算
    for text, want in [("十五", 15), ("二十", 20), ("一百二十", 120),
                       ("三千零六", 3006), ("两", 2), ("十", 10), ("三十五", 35)]:
        got = cn2num(text)
        if got != want:
            fails.append(f"cn2num({text!r}) = {got}，期望 {want}")

    print()
    if fails:
        print(f"✗ {len(fails)} 项不通过：")
        for f in fails:
            print("  -", f)
        return 1
    print(f"✓ {len(CASES)} 个用例 + cn2num 换算全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
