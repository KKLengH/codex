"""名单型文档的"关键要素"——用本地统计，不用模型读原文。

## 为什么单独写一个

名单型文档（立项名单、花名册、资产清单）的"关键要素"和条款式文档完全相反：

* 条款式（合同、通知）：读者要知道**具体条款**——「合同期限 3 年、工时 8 小时」，
  这些只能从原文里读出来，模型最合适；
* 名单型（2,817 行立项名单）：读者要知道**规模与结构**——
  「共 2,817 项、覆盖 735 所高校、24 个学科、青年基金占 57.4%」，
  这些全部可以从表格**本地算出来**，一个字都不需要模型。

反过来，让模型读前 3000 字去抽要素，抽出来的是**名单里第一条记录**：

    项目类别 青年基金项目 / 项目编号 25YJC710036
    项目负责人 卢孔亿 / 依托学校 安徽财经大学

这对一份 2,817 行的名单毫无意义——读者会以为系统只看了第一行。
实测就是这么发生的。

**所以：名单型文档的画像由本地统计生成，模型只负责"这是什么文档"这类定性判断。**
这也符合项目一贯的分工——数值与结构本地算，语义交给模型。
"""

from __future__ import annotations

import re
from collections import Counter

# 名单型文档的画像最多给几条。8 条是卡片布局的舒适上限。
_MAX_ELEMENTS = 8


def _fmt(n: int) -> str:
    return f"{n:,}"


def roster_elements(rs) -> list[dict]:
    """从一张名单表算出"规模概览"要素。

    返回结构和 `llm_profile.key_elements` 一致（label / value / evidence），
    这样报告模板不用改。`evidence` 填本地计算的依据，让读者知道数是怎么来的。
    """
    rows = list(getattr(rs, "rows", []) or [])
    cols = list(getattr(rs, "columns", []) or [])
    if not rows or not cols:
        return []

    n = len(rows)
    # 量词跟着"这一行是什么"走，用和图里同一套推断（见 findings._count_unit）。
    from ..planner.findings import _count_unit

    unit = _count_unit(rs)
    out: list[dict] = [{
        "label": "记录总数",
        "value": f"{_fmt(n)} {unit}",
        "evidence": f"表格共 {_fmt(n)} 行有效记录",
    }]

    types = getattr(rs, "types", {}) or {}
    # **不能用 `types == "category"` 选列。** 类型判定看的是"唯一值占比"：
    # 一份 31 行的名单里学校恰好 31 个（每校 1 项），这列会被判成 `id`，
    # 于是"覆盖 31 所学校"这条最有用的信息被过滤掉，画像只剩"记录总数"。
    # 名单的规模概览要的是"这列能不能当实体维度"，判据是**取值短**（≤8 字），
    # 而不是"有没有重复"。长标题（项目名称，中位 10+ 字）由长度挡掉。
    cat_cols: list[tuple[int, str]] = []
    for c in cols:
        if types.get(c) == "numeric":
            continue
        # 序号/编号类列是行号，不是维度 —— "覆盖 31 个序号"等于说"有 31 行"。
        # 它还会占掉 8 条要素里的一个名额，把「记录总数」挤出去（实测发生过）。
        if re.fullmatch(r"(序号|编号|行号|No\.?|id|ID|#)", c.strip()):
            continue
        vals = [str(r.get(c, "")).strip() for r in rows]
        vals = [v for v in vals if v]
        if len(vals) < 3:
            continue
        # **编号列排除。** 列名不一定叫"批准号"（也可能叫"项目编号""证书号"），
        # 但取值形态是稳定的：`23AKS001`、`25YJC710036` ——
        # 2 位数字 + 2~4 位大写字母 + 3~5 位数字。
        # 这种列逐行唯一，"覆盖 3578 个批准号"等于说"有 3578 行"，
        # 还会占掉 8 条要素里的名额（实测把「项目类别构成」挤到了后面）。
        code_like = sum(1 for v in vals
                        if re.fullmatch(r"\d{2}[A-Z]{2,6}\d{3,6}", v))
        if code_like >= len(vals) * 0.8:
            continue
        med = sorted(len(v) for v in vals)[len(vals) // 2]
        if med <= 8:
            # **按基数升序**：类别少的列信息量大（"3 类各占多少"比
            # "31 个学校各 1 条"有用），排在前面才不会被 8 条上限截掉。
            cat_cols.append((len(set(vals)), c))
    cat_cols = [c for _, c in sorted(cat_cols)]
    num_cols = [c for c in cols if types.get(c) == "numeric"]

    # 各分类列的基数：只说"覆盖多少类"，不堆明细
    for c in cat_cols[:_MAX_ELEMENTS - 2]:
        vals = [str(r.get(c, "")).strip() for r in rows]
        vals = [v for v in vals if v]
        if not vals:
            continue
        cnt = Counter(vals)
        k = len(cnt)
        if k < 2:
            continue
        # **跳过"条目名"列，但保留"实体名"列。**
        # 两者都可能是逐行唯一，含义完全不同：
        #   `项目名称` 逐行唯一 → 每行一个标题，说"覆盖 39 类"是废话；
        #   `学校名称` 逐行唯一 → 202 个项目分散在 202 所学校，
        #     说"覆盖 202 个"是**这份名单覆盖多宽**的核心信息。
        # 原来的判据"逐行唯一就跳过"把后者也砍了，导致一份 202 行的辅导员
        # 名单只剩"记录总数"一条要素。
        # 改用**取值长度**区分：标题是中位 10+ 字的长句，实体名是 3–8 字的短名词。
        med = sorted(len(v) for v in vals)[len(vals) // 2]
        if med > 8:
            continue
        # 太少类（2–3 类）说构成比，多了说"覆盖多少类 + 首位"
        if k <= 3:
            share = "、".join(f"{a} {b / len(vals) * 100:.0f}%" for a, b in cnt.most_common())
            out.append({"label": f"{c}构成", "value": share,
                        "evidence": f"按「{c}」分组统计 {len(vals)} 条记录"})
        else:
            top, top_n = cnt.most_common(1)[0]
            out.append({
                "label": f"覆盖{c}",
                # 量词统一用"个"——"类"用来数学校会读成"735 类学校"，
                # 而按列名猜量词（所/家/项）是领域知识，不写。
                "value": f"{k} 个（首位 {top} {_fmt(top_n)} {unit}，占 {top_n / len(vals) * 100:.0f}%）",
                "evidence": f"「{c}」去重后 {k} 个取值",
            })

    # 数值列给合计——名单里最常见的是经费/金额
    for c in num_cols[:1]:
        total = 0.0
        got = 0
        for r in rows:
            v = str(r.get(c, "")).strip().replace(",", "")
            try:
                total += float(v)
                got += 1
            except (TypeError, ValueError):
                continue
        if got >= n * 0.5 and total:
            out.append({"label": f"{c}合计",
                        "value": f"{total:,.0f}（{got} 条有值）",
                        "evidence": f"对「{c}」求和"})

    return out[:_MAX_ELEMENTS]


def apply_roster_profile(profile: dict | None, recordsets) -> dict | None:
    """把名单型文档的要素换成规模概览，其余字段（是什么/重点）保留模型的判断。

    只在"整份文档就是一张名单表"时生效——财报那种几十张表的文档，
    各表规模不同，套一个"记录总数"没有意义（而且会掩盖真正的财务指标）。
    """
    # 多页名单先被合成一张。这里不再要求「表格记录集恰好一张」，
    # 否则山东这种 48 张同构表的画像仍会停在模型读到的第一行。
    from .roster_insight import select_roster_recordset

    rs = select_roster_recordset(recordsets)
    if rs is None:
        return profile

    els = roster_elements(rs)
    if els:
        from ..planner.findings import _count_unit

        unit = _count_unit(rs)
        profile = dict(profile or {})
        profile.setdefault("doc_type", "roster")
        profile.setdefault("what_it_is", "这是一份立项名单，下面的数字按整表统计，不是第一条记录。")
        profile["key_elements"] = els
        # 名单的"重点"也不该是模型猜的：读者要看的就是结构分布
        profile["suggested_focus"] = (
            f"重点看各维度的分布是否集中、以及 {len(getattr(rs, 'rows', [])):,} {unit}"
            "覆盖了多宽的范围"
        )
    return profile
