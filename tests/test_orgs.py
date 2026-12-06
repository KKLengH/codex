"""机构实体抽取规则的夹具测试（方向 A：机构实体精确率）。

六条规则全部是"在留出集上看到误报 → 反推结构 → 加判据"得到的。
每条都配**对照组**：既要证明该挡的挡住了，也要证明没把真机构误杀。

  ① 并列切分       `市住建局会同市发改委` / `清华大学与浙江大学` → 两条
  ② 后缀截断去重   `联合国教科文组织` 不再带出 `国教科文组织`
  ③ 泛称过滤       `人民政府` / `市政府各部门` / `直属机构` / `母公司` 不是具名机构
  ④ 描述性中心     `成为五凉文化中心` 是描述；`产品研发中心` 是真机构
  ⑤ 左侧吞词       `陈守拙从浙江农业大学` → 浙江农业大学
  ⑥ 标题入样本     机构只出现在标题里时（`# 市生态环境局 …工作总结`）也要抽到

运行：python tests/test_orgs.py
"""

from __future__ import annotations

import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docviz.analyzers.entities import (  # noqa: E402
    _accept_org, _drop_suffix_fragments, _org_parts,
)
from docviz.config import Config  # noqa: E402
from docviz.extractors import extract_file  # noqa: E402
from docviz.analyzers.entities import extract_entities  # noqa: E402


# ---------------------------------------------------------------- ① 并列切分
SPLIT_CASES: list[tuple[str, str, list[str]]] = [
    ("会同", "市住建局会同市发改委", ["市住建局", "市发改委"]),
    ("与", "清华大学与浙江大学", ["清华大学", "浙江大学"]),
    ("以及", "北京大学以及清华大学", ["北京大学", "清华大学"]),
    ("单个机构·不该切", "暨南大学", ["暨南大学"]),
    ("单个机构·不该切2", "对外经济贸易大学", ["对外经济贸易大学"]),
]


# ---------------------------------------------------------------- ②③④⑤ 单条清洗
# (说明, 原文片段, 上下文, 期望结果；空串 = 应当被挡掉)
ACCEPT_CASES: list[tuple[str, str, str, str]] = [
    # 正常机构：一个都不许动
    ("正常·大学", "浙江大学", "", "浙江大学"),
    ("正常·长公司名", "宁德时代新能源科技股份有限公司", "",
     "宁德时代新能源科技股份有限公司"),
    ("正常·研发中心（对照组）", "产品研发中心", "产品研发中心负责算法。", "产品研发中心"),
    # ③ 泛称：普通名词，不是具名机构
    ("泛称·人民政府", "人民政府", "", ""),
    ("泛称·区人民政府", "区人民政府", "", ""),
    ("泛称·市政府", "市政府", "", ""),
    ("泛称·市政府各部门", "市政府各部门", "", ""),
    ("泛称·直属机构", "直属机构", "", ""),
    ("泛称·母公司", "母公司", "", ""),
    ("泛称·乡镇监测站", "乡镇监测站", "", ""),
    # ④ 描述性中心：系词/变化动词直接前置
    ("描述·成为中心", "五凉文化中心", "佛教东渐，成为五凉文化中心。", ""),
    ("描述·作为基地", "研学基地", "这里作为研学基地。", ""),
    # ⑤ 左侧吞进人名/动词/金额
    ("吞词·从", "陈守拙从浙江农业大学", "", "浙江农业大学"),
    ("吞词·给", "万元捐赠给浙江农业大学", "", "浙江农业大学"),
    ("吞词·当选", "陈守拙当选中国工程院", "", "中国工程院"),
    # ⑥ 院士的"院"被当成后缀 → 折叠
    ("院士折叠", "中国工程院院", "", "中国工程院"),
]


def _check_split() -> int:
    bad = 0
    for note, raw, want in SPLIT_CASES:
        got = _org_parts(raw)
        if got != want:
            print(f"FAIL 并列 {note}: {raw!r} → {got}，期望 {want}")
            bad += 1
        else:
            print(f"ok   并列 {note:16s} {raw} → {got}")
    return bad


def _check_accept() -> int:
    bad = 0
    for note, raw, ctx, want in ACCEPT_CASES:
        got = _accept_org(raw, ctx)
        if got != want:
            print(f"FAIL 清洗 {note}: {raw!r} → {got!r}，期望 {want!r}")
            bad += 1
        else:
            print(f"ok   清洗 {note:22s} {raw} → {got!r}")
    return bad


def _check_dedup() -> int:
    bad = 0
    # 后缀副本必须去掉
    c = Counter({"联合国教科文组织": 1, "国教科文组织": 1, "市财政局": 1, "财政局": 1})
    _drop_suffix_fragments(c)
    if set(c) != {"联合国教科文组织", "市财政局"}:
        print(f"FAIL 去重（后缀副本）: {dict(c)}")
        bad += 1
    else:
        print(f"ok   去重（后缀副本）→ {sorted(c)}")
    # 对照组：前缀关系不能去（中国科学院 / 中国科学院大学 是两个真机构）
    c2 = Counter({"中国科学院": 1, "中国科学院大学": 1})
    _drop_suffix_fragments(c2)
    if set(c2) != {"中国科学院", "中国科学院大学"}:
        print(f"FAIL 去重（误伤前缀关系）: {dict(c2)}")
        bad += 1
    else:
        print(f"ok   去重（保留前缀关系）→ {sorted(c2)}")
    return bad


def _check_title() -> int:
    """机构只出现在标题里时必须能抽到（`model.text()` 不含标题）。"""
    bad = 0
    tmp = Path(tempfile.gettempdir()) / "docviz_org_title.md"
    tmp.write_text(
        "# 市生态环境局 2025 年度工作总结\n\n"
        "今年全市空气质量优良天数达到 312 天，同比提高 3.2 个百分点。\n",
        encoding="utf-8",
    )
    cfg = Config.load()
    cfg.llm.enabled = False
    cfg.llm.subject_resolve = False
    cfg.llm.subject_auto = False
    cfg.llm.extract_resolve = False
    ents = extract_entities(extract_file(str(tmp), cfg), cfg)
    names = [x["name"] for x in ents["orgs"]]
    if "市生态环境局" not in names:
        print(f"FAIL 标题入样本: orgs={names}")
        bad += 1
    else:
        print(f"ok   标题入样本 → {names}")

    # 对照组：泛称标题不该造出机构
    tmp.write_text("# 工作总结\n\n今年全市空气质量优良天数达到 312 天。\n", encoding="utf-8")
    ents2 = extract_entities(extract_file(str(tmp), cfg), cfg)
    names2 = [x["name"] for x in ents2["orgs"]]
    if names2:
        print(f"FAIL 泛称标题误造机构: {names2}")
        bad += 1
    else:
        print(f"ok   泛称标题不造机构 → {names2}")
    tmp.unlink(missing_ok=True)
    return bad


def main() -> int:
    bad = _check_split() + _check_accept() + _check_dedup() + _check_title()
    if bad:
        print(f"\n✗ {bad} 个用例失败")
        return 1
    print("\n✓ 机构规则夹具全部通过（并列 5 + 清洗 16 + 去重 2 + 标题 2）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
