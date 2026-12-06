"""L3 表达层：结论 → 图表规格。

这里只描述"画什么"（类型、类目、序列、口径），
主题色/字体/交互由前端按报告风格统一施加。
前端按 spec.type 分派渲染器，因此新增图表类型不需要改模板。

选型规则（结论意图 × 数据形态 × 类别基数）：
    构成  类别 3-14、存在集中   → 环形 donut
    排名  类别 >4、头部差距≥2倍 → 横向条形 bar-h
    趋势  时间维度 ≥3 个时点    → 折线 line（带面积）
    交叉  两类别维度列联        → 热力图 heatmap
    分布  数值样本 ≥15          → 直方图 histogram
    集中度 类别 ≥5 且头部贡献高 → 帕累托 pareto
    对比  分组均值差异 ≥1.8 倍  → 纵向条形 bar-v
    关联  共现词对              → 关系图 graph
"""

from __future__ import annotations

CHART_LABELS = {
    "donut": "环形图",
    "bar-h": "横向条形图",
    "bar-h-stack": "堆叠条形图",
    "bar-v": "纵向条形图",
    "bar-growth": "增速图（柱+折线双轴）",
    "line": "折线图",
    "heatmap": "热力图",
    "histogram": "直方图",
    "pareto": "帕累托图",
    "graph": "关系网络图",
}

RATIONALE = {
    "composition": "要看「谁占多少」，且类别数适中——环形图能同时读出各扇区占比与整体构成。",
    "ranking": "要比较条目间大小且名称较长——横向条形按降序排列，长短一目了然。",
    "trend": "横轴是有序时间且关注变化方向——折线（加面积强调量级）最贴合。",
    "growth": "要在同一条时间轴上同时读「量」与「增长的快慢」——环比增速柱（零轴分界，可正可负）"
              "叠加当期值折线（次轴）；只在增速确有分化时才画，恒定增长交给折线就够了。",
    "cross": "两个类别维度的联合分布——热力图用颜色深浅表达单元格密度，比堆叠柱更易定位异常格。",
    "stacked": "要同时读「谁的总量大」与「它内部怎么构成」——堆叠条形把总量排序与结构分解合在一张图，"
               "适合分组数适中、内部构成又有真实差异的情形。",
    "distribution": "连续数值的取值形态——直方图按等宽分箱，能看出峰值、偏态与离群。",
    "pareto": "关注头部贡献与累计占比——柱+累计折线的双轴组合是标准帕累托表达。",
    "contrast": "分组均值的横向比较，类别名短——纵向条形即可。",
    "cooccurrence": "词对之间的关系强度而非量级——关系图能呈现议题簇。",
}


def spec_to_table(spec: dict) -> dict:
    """把图表规格降级成纯文本数据表，供论文取数。"""
    t = spec.get("type")
    if t == "graph":
        return {"cols": ["源词", "目标词", "同现次数"],
                "rows": [[l["source"], l["target"], l["value"]] for l in spec.get("links", [])]}
    if t == "heatmap":
        x, y = spec.get("x", []), spec.get("y", [])
        grid = [[0] * len(x) for _ in y]
        for j, i, v in spec.get("data", []):
            grid[i][j] = v
        return {"cols": [""] + x, "rows": [[y[i]] + grid[i] for i in range(len(y))]}
    if t == "pareto":
        return {"cols": ["类别", "数值", "累计占比%"],
                "rows": [[c, spec["values"][i], spec["cum"][i]]
                         for i, c in enumerate(spec.get("categories", []))]}
    cats = spec.get("categories", [])
    sers = spec.get("series", [])
    if not sers:
        return {"cols": ["类别"], "rows": [[c] for c in cats]}
    cols = ["类别"] + [s["name"] for s in sers]
    rows = []
    for i, c in enumerate(cats):
        rows.append([c] + [s["data"][i] if i < len(s["data"]) else "" for s in sers])
    return {"cols": cols, "rows": rows}
