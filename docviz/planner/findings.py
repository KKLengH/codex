"""L2 结论层：从记录集反推"值得说的判断"，并给每个判断打显著性分。

这一层是"模板套图表"与"结论驱动出图"的分水岭：
不是先决定画什么图，而是先在数据上试七种分析视角，
只有显著性达标的视角才允许出图 —— 达不出的直接丢弃，报告里不留空图。

七种视角：
  composition 构成     单维度占比，看是否集中
  ranking     排名     多类别排序，看头部差距
  trend       趋势     时间维度上的变化与拐点
  growth      增速     环比增速的变化，看增长在加速还是减速
  cross       交叉     两维度列联，看是否有关联
  distribution分布     数值维度的分布形态与离群
  pareto      集中度   累计占比，看头部贡献
  contrast    对比     章节/分组间的指标差异
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from ..nlp.segment import split_sentences
from ..nlp.tokenizer import tokenize
from ..nlp.units import is_unit_word
from .records import RecordSet, looks_numeric, to_num

# 「章节」是报告自身的结构标记，不是文档内容的维度。
# 「单位」不在这里：中文表格里它既可能是量纲（项/万元/%），也可能是承担单位，
# 一刀切按列名跳过会把"各承担单位的立项数排名"这种主力图直接抹掉，
# 因此改由 _is_unit_col() 按内容判定。
_SKIP_COLS = {"章节", "所在章节"}
# `所在章节` 与 `章节` 是同一个东西的两种列名 —— 它是**我们切分文档的产物**，
# 不是文档内容。`所在章节分布（前 20 名）` 说明的是"我们的切章器把内容切成了
# 20 段、其中某段最长"，读者拿不到任何关于文档的信息，却因为 head/med 倍数大
# 而显著性打满 1.0，长期霸占榜首（实测半年报里它挤掉了真正的财务排行）。
# 自动生成的占位列名（表头没识别出来时 `_from_tables` 填的 `列1/列2/…`）。
# **只用于排除数值列**：数值列名叫 `列8` 时，我们根本不知道在量什么，
# 画出来就是「列8集中度（帕累托）」这种读者无法理解的图 —— 宁可不出。
# 但类别列不能排除：`列1` 的内容往往就是行标签（`营业收入`/`营业成本`），
# 排除它会把整张财务表的排名图一起砍掉（实测 74 张表一张图都出不来）。
_AUTO_COL = re.compile(r"^列\d+$")
# 占位值：规则抽不出主体时填的"（未指明）"不是一类事物，不能进分组统计，
# 否则"各主体的数值对比"里会出现一个"（未指明）"分组，读者会以为真有这么个对象。
_PLACEHOLDER = {"（未指明）", "(未指明)", "未指明", "未知", "无", "-", "—", ""}
_MAX_CATEGORIES = 14
# 超过 _MAX_CATEGORIES 时**不放弃占比图**，而是折叠成「前 N 名 + 其他」。
# 26 所高校画 26 片饼图没法读，但"某所高校占资助总额多少"是读者真正要问的问题，
# 直接不出图等于把这个问题丢掉。9 片（8 + 其他）是能读的。
_TOP_N = 8
_RANK_FULL_LIMIT = 35      # 基数在此以内：排名图全量展示（参照报告画全了 29 类 / 31 省 / 30 校）
_RANK_TOP_N = 20           # 超过上面的上限时：取前 N 名，其余合并在口径里注明
# 帕累托是竖柱 + 累计折线：类别一多，柱挤成一排、标签要旋转 30°，
# 反而读不出"头部贡献"。高基数交给横向条形（参照报告的 31 省 / 29 类都用它）。
_PARETO_MAX_CATS = 12
_PARETO_MAX_PER_DOC = 2    # 同一份报告里帕累托最多 2 张，避免一种图型霸屏
# 计数口径优先的容差：计数图比本维度最优解低多少以内仍算"同样值得画"
_COUNT_PRIORITY_SLACK = 0.25
# 复合图（交叉热力图 + 堆叠条形）加起来最多 3 张：这类图信息密度高、
# 读起来费劲，出多了会把单维度的主力图（排名、构成、趋势）挤掉。
_STACKED_MAX_PER_DOC = 1


@dataclass
class Finding:
    kind: str
    title: str
    claim: str
    salience: float
    strength: str                 # 强 | 中 | 弱
    dim: str = ""                 # 所作用的维度，用于同维度去重
    chart: dict = field(default_factory=dict)
    table: dict = field(default_factory=dict)
    basis: str = ""               # 结论依据（口径说明）
    derived: bool = False         # 数值是否为编码/推导所得（非原文字面数值）
    count_based: bool = False     # 口径是「计数」而非「对某数值列求和/均值」
                                  # 同维度择优时计数优先：名单类文档的叙事主体是数量与结构
    meta: bool = False            # 只用「元维度」（文本标注层）得出的结论，
                                  # 与内容层并存时排在内容层之后
    src: str = ""                 # 来源记录集的通道（table / triples / text-units…）。
                                  # 用于"表格保底"：见 build_findings 末尾。


# ---------------------------------------------------------------- 统计量

def _entropy(counts: list[float]) -> float:
    total = sum(counts)
    if total <= 0:
        return 0.0
    return -sum((c / total) * math.log(c / total + 1e-12) for c in counts if c > 0)


def _evenness(counts: list[float]) -> float:
    """归一化熵：1=完全均匀，0=全部集中在一类。"""
    k = len(counts)
    if k <= 1:
        return 0.0
    return _entropy(counts) / math.log(k)


def _hhi(counts: list[float]) -> float:
    total = sum(counts)
    if total <= 0:
        return 0.0
    return sum((c / total) ** 2 for c in counts)


def _strength(s: float) -> str:
    return "强" if s >= 0.45 else ("中" if s >= 0.28 else "弱")


def _evidence_factor(n: int) -> float:
    return min(1.0, n / 20.0)


# ---------------------------------------------------------------- 切片工具

def _measure_col(rs: RecordSet) -> str | None:
    """挑出"被度量的那一列"。

    不能简单取第一个数值列 —— 名单里的「序号」也是数值，但它是行号不是度量。
    优先按列名语义挑（经费/金额/数量…），否则取最右侧的数值列。
    """
    nums = _num_cols(rs)
    if not nums:
        return None
    # 语义型度量优先于位置型度量：情感、密度比"句长/序号"更值得出图
    for c in nums:
        # 「等级」优先于「强度」：等级带方向（可正可负），能支撑双向对比；强度只有大小
        if re.search(r"等级|程度|刻度|情感|情绪|得分|评分|指数|满意度|密度|权重|热度", c):
            return c
    for c in nums:
        if re.search(r"经费|金额|数量|项数|数值|分数|占比|比例|率|万元|亿元|元$|人数|次数|产出|规模|面积", c):
            return c
    return nums[-1]


def _dim_spread(rs: RecordSet, col: str) -> float:
    """维度离散度 = 唯一值数 / 记录数。越接近 1 越像标识列而不是维度。"""
    vals = [str(r.get(col, "")).strip() for r in rs.rows if str(r.get(col, "")).strip()]
    return len(set(vals)) / max(1, len(vals))


def _is_unit_col(rs: RecordSet, col: str) -> bool:
    """这一列是不是量纲列（值全都是「项」「万元」「%」这类计量单位）。

    按内容判，不按列名判——中文表格里名为"单位"的列两种含义都有：
    计量单位（跳过，它不是维度）与承担单位（保留，它往往是主力排名维度）。
    """
    vals = [str(r.get(col, "")).strip() for r in rs.rows]
    vals = [v for v in vals if v and v not in _PLACEHOLDER]
    if not vals:
        return False
    hit = sum(1 for v in vals if is_unit_word(v))
    n = len(vals)
    if hit / n < 0.8:
        return False
    nuniq = len(set(vals))
    # 量纲列可以有几十种单位（综合统计文档把全文档的量纲都沉淀到这一列），
    # 而普通分类维度（主体/指标）轻易不会有这么多种取值；
    # 命中率极高时即使取值很多也一定是量纲列，不该被唯一值上限误杀。
    return nuniq <= 40 or hit / n >= 0.95


# ---------------------------------------------------------------- 计数单位
# **"条"是数据库的行数单位，不是读者语言里的量词。**
# 实测读者看到「管理学 313 条」的第一反应是问"条是什么" ——
# 这说明它把内部实现（`len(rows)`）直接暴露到了界面上。
#
# 下面这张表是**措辞映射，不是判据**：它只影响图上那个字写什么，
# 不影响任何数字、任何筛选。所以和"不写领域词表"那条纪律不冲突 ——
# 那条纪律针对的是"用词表去识别实体/切词"，猜错了会导致数据错误；
# 这里猜错了只是措辞不精确，而且有"个"兜底。
#
# 顺序有意义：先匹配更具体的（项目/课题），再匹配泛的（单位）。
_COUNT_UNITS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("项目", "课题", "立项"), "项"),
    (("专利",), "件"),
    (("论文", "文章", "文献"), "篇"),
    (("著作", "图书", "教材"), "部"),
    (("企业", "公司", "厂商", "机构", "单位"), "家"),
    (("城市", "地区"), "座"),
    (("学校", "高校", "大学", "院校"), "所"),
)


def _count_unit(rs: RecordSet) -> str:
    """计数型图表的量词：这一行代表什么，就用什么量词。

    从**列名**推断（"这一列叫『项目名称』，说明每行是一个项目"），
    这是语法层面的推断，不需要知道文档属于哪个领域。
    推断不出就用"个" —— 中性，不会误导。
    """
    cols = list(getattr(rs, "columns", []) or [])
    for words, unit in _COUNT_UNITS:
        for c in cols:
            if any(w in c for w in words):
                return unit
    return "个"


def _cat_cols(rs: RecordSet) -> list[str]:
    """可用作分组维度的类别列：排除标识性的列（几乎每条一个值）。

    **不排除 `列N`**：表头没识别出来时，`列1` 往往正是行标签列，
    它的**内容是可读的**（`营业收入`、`营业成本`…），只是列名没认出来。
    排除它等于把整张财务表的排名图一起砍掉 —— 实测 74 张表 48 张有数值列，
    却一张图都出不来，就是这条造成的。
    列名不可读只影响标题措辞，不影响"这一列装的是不是分组维度"。
    """
    exclude = set(_SKIP_COLS) | set(getattr(rs, "group_exclude", None) or [])
    cols = [c for c in rs.columns
            if rs.types.get(c) == "category" and c not in exclude
            and not _AUTO_COL.match(c.strip())]
    out = []
    for c in cols:
        vals = [str(r.get(c, "")).strip() for r in rs.rows]
        vals = [v for v in vals if v and v not in _PLACEHOLDER]
        # 非空取值只有一个的维度，任何"构成/分布"视角画出来都是一整块或一个扇区。
        # 这种图看着有模有样，实际信息量为零（曾出过「经费 占 100.0%」的环形图），
        # 而且不均衡度还会算出 1.00，看着像"高度集中"的强结论。
        if len(set(vals)) < 2:
            continue
        # **阈值随行数变，不能全局放宽。**
        # 0.6 这个值的本意是挡住"条目名"列：一份 60 行的名单，
        # `项目名称` 有 39 个不同取值（0.65），它不是维度，是每行一个标题。
        # 但 0.6 对**小样本**太严：13 行的教育部新疆名单，8 个学科 / 13 行 = 0.62，
        # 差 0.02 被挡掉，整份名单 0 张图 —— 而 13 行本来就装不下 20 个类别。
        # 全局改成 0.85 会反过来放进条目名（实测「项目名称分布（前 20 名）」
        # 和「项目名称构成」两张噪声图，还挤掉了「各关联方的期末余额排行」）。
        # 所以：**行数够多时用 0.6（挡条目名），行数少时用 0.85（放过小表）。**
        limit = 0.6 if len(rs.rows) >= 30 else 0.85
        if _dim_spread(rs, c) <= limit and not _is_unit_col(rs, c):
            out.append(c)
    return out


def _num_cols(rs: RecordSet) -> list[str]:
    # 必须和 _cat_cols 用同一套排除规则。否则"原句"这种列一旦被判成 numeric
    # 就会出一张「原句分布形态」——实测 PPI 月报的表格被抽成竖排单列后，
    # "原句"就是 "1.2" 这种纯数字串，_profile 判它是数值列，
    # 于是报告里冒出一条"原句的取值集中在 x~y 区间"的伪结论。
    exclude = set(_SKIP_COLS) | set(getattr(rs, "group_exclude", None) or [])
    return [c for c in rs.columns
            if rs.types.get(c) == "numeric" and c not in exclude
            and not _AUTO_COL.match(c.strip())]


def _time_cols(rs: RecordSet) -> list[str]:
    """趋势轴：真实时间列，或"进度"这类有序分桶列。"""
    return [c for c in rs.columns if rs.types.get(c) in ("time", "ordinal")]


def _real_time_cols(rs: RecordSet) -> list[str]:
    """只有真正的时期列才能算"增速"。

    环比增速的前提是"等间距的时期"：2021→2022→2023，每步都是一年。
    有序分桶列（进度 10-20%、阶段、档位）没有这个前提——在它上面算增速
    等于对一串不等间距的刻度求二阶差分，数字能算出来，但读不出任何结论。
    趋势（trend）可以走分桶轴，增速（growth）不行。
    """
    return [c for c in rs.columns if rs.types.get(c) == "time"]


def _unit_scope(rs: RecordSet) -> tuple[RecordSet, str]:
    """把记录集限定在同一量纲内。

    "项""万元""%"混在一个数值列里求和或求均值是没有意义的，
    所以凡涉及数值的视角，都只取占比最高的那个量纲，并在口径里写明。
    """
    unit_col = next((c for c in rs.columns if _is_unit_col(rs, c)), None)
    if not unit_col:
        return rs, ""
    cnt: Counter = Counter(str(r.get(unit_col, "")).strip() for r in rs.rows)
    cnt.pop("", None)
    if len(cnt) <= 1:
        return rs, (list(cnt)[0] if cnt else "")
    unit, _n = cnt.most_common(1)[0]
    keep = [r for r in rs.rows if str(r.get(unit_col, "")).strip() == unit]
    sub = RecordSet(name=rs.name, source=rs.source, columns=rs.columns,
                    rows=keep, types=rs.types, note=rs.note)
    return sub, unit


def _group_count(rs: RecordSet, col: str) -> Counter:
    c: Counter = Counter()
    for r in rs.rows:
        v = str(r.get(col, "")).strip()
        if v:
            c[v] += 1
    return c


def _group_avg(rs: RecordSet, col: str, val_col: str) -> tuple[Counter, Counter]:
    """按组求均值（返回均值与样本数）。

    求和只对"计数型"记录有意义；情感分、密度这类度量，
    组间样本数不同时求和比的是篇幅不是水平，必须取均值。
    """
    agg: dict[str, list[float]] = defaultdict(list)
    for r in rs.rows:
        k = str(r.get(col, "")).strip()
        v = to_num(r.get(val_col, ""))
        if k and k not in _PLACEHOLDER and v is not None:
            agg[k].append(v)
    return (Counter({k: round(sum(v) / len(v), 3) for k, v in agg.items()}),
            Counter({k: len(v) for k, v in agg.items()}))


def _group_sum(rs: RecordSet, col: str, val_col: str | None) -> tuple[Counter, Counter]:
    s: Counter = Counter()
    n: Counter = Counter()
    for r in rs.rows:
        k = str(r.get(col, "")).strip()
        if k in _PLACEHOLDER:
            continue
        if val_col:
            v = to_num(r.get(val_col, ""))
            if v is None:
                continue
        else:
            v = 1
        s[k] += v
        n[k] += 1
    return s, n


def _has_negative(s: Counter) -> bool:
    """这一组聚合值里有没有负数。

    「构成 / 帕累托」本质是"各部分占整体的多少"，前提是各部分同号且非负。
    一旦出现负值，`v / total` 会算出 -180% 或 240% 这种数 —— 图照样能画出来，
    但每个扇形的角度都是错的，而且看不出来是错的。宁可不出图。
    """
    return any(v < 0 for v in s.values())


def _is_roster(rs: RecordSet) -> bool:
    """名单型记录集：行数多 + 有唯一标识列。

    判据来自"这类文档的叙事主体是什么"，不是体裁白名单：

      · 立项名单、花名册、通讯录、资产清单 —— 读者要的是「哪个学科/省/单位有几个」，
        也就是**数量与结构**；
      · 财务报表 —— 读者要的是「谁的钱多」，也就是**金额**。

    区分它们的可靠信号：名单**每一行是一个独立个体**（有唯一的名称/编号列），
    而且**行数足够多**（≥25，财务表通常 10–20 行）。
    """
    # **门槛分两档。** 25 行是为了把财务报表（通常 10–20 行、有金额列）
    # 排除在外。但纯文本名单（没有数值列）不存在这个混淆：
    # 实测一份 13 行的教育部新疆项目名单，每行一个项目、5 个字段全是文本，
    # 它就是要"看分布"，却因为够不着 25 行被当成普通文档 ——
    # 结果画像给的是"项目类型：青年基金项目"（第一条记录），
    # 图出的是「论述功能 × 情感 交叉分布」（对名单毫无意义）。
    if not any(rs.types.get(c) == "id" for c in rs.columns):
        return False
    if len(rs.rows) >= 25:
        return True
    has_num = any(rs.types.get(c) == "numeric" for c in rs.columns)
    return len(rs.rows) >= 10 and not has_num


# ---------------------------------------------------------------- 视角生成器

def _f_composition(rs: RecordSet, col: str, val_col: str | None) -> Finding | None:
    # 混指标的"构成"同样无意义：占比的分母是几个不同指标的和。
    if val_col and _mixed_indicators(rs):
        return None
    sums, counts = _group_sum(rs, col, val_col)
    if len(sums) < (2 if _is_roster(rs) else 3):
        return None
    # **高基数不放弃，折叠成「前 8 名 + 其他」。**
    # 原来超过 14 类直接 return None —— 于是 26 所高校的名单没有占比图，
    # 读者想问的"某所高校占资助总额多少"就永远得不到回答。
    # 折叠后仍是 9 片，读得懂；"其他"那一片明确标了几类，不会假装完整。
    folded = 0
    if len(sums) > _MAX_CATEGORIES:
        ranked = sorted(sums.items(), key=lambda kv: -kv[1])
        head, rest = ranked[:_TOP_N], ranked[_TOP_N:]
        folded = len(rest)
        rest_sum = sum(v for _, v in rest)
        if rest_sum:
            label = f"其他（{folded} 类）"
            sums = dict(head)
            sums[label] = rest_sum
            counts = dict(counts)
            counts[label] = sum(counts.get(k, 0) for k, _ in rest)
        else:
            sums = dict(head)
    total = sum(sums.values())
    if total <= 0:
        return None
    if val_col and _has_negative(sums):
        return None                        # 带符号的量算占比无意义，见 _has_negative
    items = sorted(sums.items(), key=lambda kv: -kv[1])
    # **「其他」永远是最后一片，不参与"首位/集中度"的计算。**
    # 它是合并项，18 个小类加起来的和天然最大 —— 若按数值排序，它会以
    # "首位 其他（18 类）占 34.4%" 的身份出现在结论里，读者会以为
    # "其他"是一个真实类别，而实际上它什么也没说。
    items.sort(key=lambda kv: kv[0].startswith("其他（"))
    real_vals = [v for k, v in items if not k.startswith("其他（")]
    if not real_vals:                     # 极端情况：全都折叠了
        real_vals = [v for _, v in items]
    share1 = real_vals[0] / total
    top3 = sum(real_vals[:3]) / total if len(real_vals) >= 3 else share1
    imb = 1 - _evenness(real_vals)
    spread = (real_vals[0] - real_vals[-1]) / real_vals[0] if len(real_vals) > 1 and real_vals[0] else 0
    coverage = sum(counts.values()) / max(1, len(rs.rows))
    # **高基数维度还要看首位占比。** `spread = (最大-最小)/最大` 对 600 个类目
    # 恒接近 1（最小必然是 1，最大总有几十），于是"分布极散"会被算成"很有集中度"。
    # 实测一份 2,765 行的国社科名单：600 家责任单位、首位占 1.3%、
    # 不均衡度 0.00，却出了「责任单位构成（前 8 名 + 其他）」——
    # 8 片各占 1%，读者看不出任何东西。
    # 判据：**折叠过（>14 类）且首位占比 < 5%** → 连头部都没有，不出构成图。
    # 对照组：26 所高校首位 13.2%、12 个承担单位首位 22%、32 个省各 10 个首位 9.4%
    # 都 > 5%，照常出图。
    if folded and share1 < 0.05:
        return None

    core = 0.55 * imb + 0.45 * spread
    sal = core * (0.55 + 0.45 * _evidence_factor(len(rs.rows))) * (0.5 + 0.5 * coverage)
    unit = "" if val_col else _count_unit(rs)
    if sal < 0.16:
        # 名单构成图即使相对均匀也有业务含义：三类项目、五个学科的占比
        # 本身就是读者要看的饼图。原门槛只放行「明显集中」，会把最常见的
        # 「一般/重点/青年」三类饼直接丢掉。
        if not _is_roster(rs) or len(sums) < 2:
            return None
        sal = max(sal, 0.22)
    cats = [k[:16] for k, _ in items]
    data = [round(v, 2) for _, v in items]
    claim = (
        f"「{col}」呈明显集中：{cats[0]} 占 {share1*100:.1f}%，前三位合计 {top3*100:.1f}%；"
        f"分布不均衡度 {imb:.2f}（0=完全均匀，1=完全集中）。"
        if imb >= 0.18 else
        f"「{col}」分布相对均衡：首位 {cats[0]} 占 {share1*100:.1f}%，"
        f"不均衡度仅 {imb:.2f}，未出现主导项。"
    )
    if folded:
        claim += f"（共 {len(sums) - 1 + folded} 类，图中折叠为前 {_TOP_N} 名 + 其他）"
    return Finding(
        kind="composition",
        dim=col,
        title=f"{col}构成" if not val_col else f"{col}构成（按{val_col}）",
        claim=claim,
        salience=round(sal, 3),
        strength=_strength(sal),
        count_based=not val_col,
        chart={"type": "donut", "unit": unit, "categories": cats,
               "series": [{"name": f"{col}占比", "data": data}]},
        table={"cols": [col, "数量" if not val_col else "数值", "占比%"],
               "rows": [[k, round(v, 2), round(v / total * 100, 1)] for k, v in items]},
        basis=(f"口径：按 {col} 分组，{'计数' if not val_col else '对 ' + val_col + ' 求和'}，"
               f"共 {len(rs.rows)} 条记录"
               + (f"；{folded} 个小类合并为「其他」" if folded else "")),
    )


def _log_scale_hint(vals: list) -> tuple[bool, str]:
    """判断"线性轴会不会把尾部压没"，返回 (是否建议对数刻度, 说明)。

    这不是审美问题：数值跨两个数量级时，最小的那几类在线性轴上只有一两像素，
    等于这几类在图里根本不存在——参照报告的图1 就是 2533 与 1 同线性轴。

    四条门槛，全部满足才建议：
      1. 全部为正（对数轴处理不了 0 与负数）；
      2. 最大 / 最小 ≥ 50 倍；
      3. 至少 5 个类别（类别太少时换轴反而更难读）；
      4. 至少 1/3 的类别低于最大值的 1/20——这些正是被压没的那批。
    """
    vs = [v for v in vals if isinstance(v, (int, float))]
    if len(vs) < 5 or len(vs) != len(vals) or min(vs) <= 0:
        return False, ""
    mx, mn = max(vs), min(vs)
    if mx / mn < 50:
        return False, ""
    squeezed = sum(1 for v in vs if v < mx / 20)
    if squeezed < max(2, len(vs) // 3):
        return False, ""
    return True, (f"数值跨 {mx/mn:.0f} 倍（最大 {mx:g} / 最小 {mn:g}），"
                  f"线性轴下尾部 {squeezed} 类几不可见；本图默认按对数刻度呈现，"
                  f"条长表示数量级而非倍数，可一键切回线性对照")


def _tier_claim(col: str, cats: list[str], data: list[float],
                unit: str, total: float) -> str:
    """把排名数据写成"梯队 + 断层 + 长尾"的一段话，而不是一句倍数。

    参考报告（`docs/reference_charts_review.md` 的图8）下面那段就是这么写的：

      "数字化转型与人工智能是压倒性主线……基层治理与社会治理、国家安全与风险治理
       构成第二梯队……新质生产力、中国式现代化等宏观题目占比尚小，但已见端倪。"

    **为什么这句比"首位是中位的 2.6 倍"有用**：
    "2.6 倍"只说了一个比值，读者还是不知道"后面怎么排的、哪里断了"。
    梯队 + 断层 + 长尾把**整条曲线的形状**说清楚了 —— 那才是排名图要传达的东西。

    只在**未截断**时调用（`total` 必须等于全部之和），否则长尾占比会算错。
    """
    n = len(cats)
    if n < 5 or total <= 0:
        return ""
    head = min(3, n)
    head_sum = sum(data[:head])
    pct = lambda v: v / total * 100        # noqa: E731
    # **分布均匀时不许说"梯队"。** 60 条名单摊到 26 所高校，第一名 5 条、
    # 中位 2 条 —— 这不是"梯队"，硬套梯队叙事就是编故事。
    # 判据：前三名合计不足 30% 就如实说"相对均匀"。
    if pct(head_sum) < 30:
        return (f"「{col}」共 {n} 类、{total:,.0f} {unit or '个'}，分布相对均匀："
                f"最高 {cats[0]} {data[0]:,.0f} {unit}，最低 {cats[-1]} {data[-1]:,.0f} {unit}，"
                f"前三名合计仅占 {pct(head_sum):.1f}%。")
    parts = [f"「{col}」共 {n} 类、{total:,.0f} {unit or '个'}。"]
    if head >= 2:
        rest = "、".join(f"{c} {v:,.0f} {unit}" for c, v in zip(cats[1:head], data[1:head]))
        parts.append(
            f"{cats[0]} 以 {data[0]:,.0f} {unit} 居首（占 {pct(data[0]):.1f}%），"
            f"与 {rest} 构成第一梯队，合计 {head_sum:g}{unit}（{pct(head_sum):.1f}%）。")
    # **断层只在头部找**。长尾里 `2 → 1` 的落差在数值上也是 1，
    # 但它不是"断层"，是长尾噪声 —— 实测原逻辑把断层报在"第 20 名到第 21 名"，
    # 读者看到的是一句废话。读者关心的是"第一梯队之后掉到哪"。
    limit = min(8, max(3, n // 2))
    gaps = [(data[i] - data[i + 1], i) for i in range(1, limit - 1)]
    if gaps:
        gap, gi = max(gaps)
        if gap > 0 and gap >= data[gi] * 0.2:      # 落差不足 20% 不算断层
            parts.append(
                f"断层在第 {gi + 1} 名到第 {gi + 2} 名"
                f"（{data[gi]:,.0f} → {data[gi + 1]:,.0f} {unit}，落差 {gap:g}）。")
    tail_n = n - head
    if tail_n > 0:
        tail_sum = total - head_sum
        parts.append(
            f"其余 {tail_n} 类合计 {tail_sum:g}{unit}（{pct(tail_sum):.1f}%），"
            f"单项均不超过 {data[head]:g}{unit}。")
    return "".join(parts)


def _mixed_indicators(rs: RecordSet) -> bool:
    """这一批数值是不是混了好几种指标。

    `_unit_scope` 只统一**量纲**（都归到"元"），但营收 7.9 亿、净利润 1.8 亿、
    总资产 34 亿都是"元"，混在一张图上比大小没有意义 ——
    读者会以为"总资产最高"说明公司最赚钱。

    实测一份三季报出了「各主体的数值排名」和「主体构成（按数值）」，
    把三个指标混排、混算占比。

    判据：`指标` 列有多个不同取值。这是抽取层的中间字段，
    不是文档里的分类维度 —— 拿它当"同一把尺子"是错的。
    """
    if getattr(rs, "source", "") != "triples":
        return False
    if "指标" not in (rs.columns or []):
        return False
    inds = {str(r.get("指标", "")).strip() for r in rs.rows}
    inds.discard("")
    return len(inds) > 1


def _bar_orientation(cats: list[str]) -> str:
    """短类别且数量不多 → 纵向柱；长校名或类别很多 → 横向条，避免标签重叠。"""
    labels = [str(c) for c in (cats or []) if str(c)]
    if not labels:
        return "bar-h"
    if len(labels) <= 8 and max(len(c) for c in labels) <= 6:
        return "bar-v"
    return "bar-h"


def _f_ranking(rs: RecordSet, col: str, val_col: str | None,
               min_ratio: float = 1.6, min_sal: float = 0.15) -> Finding | None:
    # **triples 的数值排名必须限定在同一指标内。**
    # `_unit_scope` 只统一了量纲（都归到"元"），但营收 7.9 亿、净利润 1.8 亿、
    # 总资产 34 亿**都是"元"**，混在一张图上比大小没有任何意义 ——
    # 读者会以为"总资产最高"说明公司最赚钱。
    # 实测一份三季报出了「各主体的数值排名」，把三个指标混排。
    # 判据：`指标` 列有多个不同取值 → 这不是同一把尺子，不出排名。
    if val_col and _mixed_indicators(rs):
        return None
    """某分类维度上的「数量/数值排名」——参考类报告的主力图形。

    两处与旧版不同的关键设计：

    1. **全量优先，不截断到前 10**。参照的立项分析报告里，学科门类画全 29 类、
       省域画全 31 个省级行政区。截断会掩盖"断层在第几名"这个核心叙事。
    2. **显著性用「头部 / 中位」的倍数，不用均匀度**。均匀度衡量的是"赢家通吃"，
       而 31 个省各被计数 1~272 次时熵很高，均匀度接近 1 → 得分趋 0 → 图被误杀。
       但这份数据恰恰有明显梯队（头部是中位的数倍）。与 `_f_subject_focus` 同一思路。
    """
    sums, _ = _group_sum(rs, col, val_col)
    if len(sums) < 4:
        return None
    items_all = sorted(sums.items(), key=lambda kv: (-kv[1], kv[0]))
    if len(items_all) <= _RANK_FULL_LIMIT:
        items = items_all
        tail_merged = 0
    else:
        items = items_all[:_RANK_TOP_N]
        tail_merged = len(items_all) - _RANK_TOP_N
    vals = [v for _, v in items]
    if vals[-1] <= 0:
        return None
    srt = sorted(vals, reverse=True)
    med = srt[len(srt) // 2] or 1e-9
    head = srt[0]
    ratio = head / med
    # 头部不明显高于中位 → 排不出梯队。默认不出图，但**名单型文档例外**
    # （见 build_findings 里的 roster 分支）：名单要回答的就是"分布"，
    # 均匀本身也是一个结论（"没有强省"），不该被这条闸门直接丢掉。
    if ratio < min_ratio:
        return None
    total_all = sum(sums.values())
    sal = _evidence_factor(len(rs.rows)) * min(1.0, (ratio - 1) / 1.5) \
        * (0.6 + 0.4 * min(1, len(sums) / 12))
    if sal < min_sal:
        return None
    # **计数型排名是元信息，要让它让位。**
    # `所在章节分布`/`主体分布`/`实体分布` 说的是"哪里提到得多"，不是"多少"；
    # 它们的 head/med 倍数天然很大（章节 53 条 vs 14 条），显著性轻松打满 1.0，
    # 于是三张「XX 分布」霸占前三名，而真正的财务排行
    # （`各关联方的期初账面余额` 0.537）永远进不了前 10。
    # 与 `derived ×0.85`、`distribution ×0.75` 同一思路：证据层级不同就按层级折减。
    #
    # **但名单型文档不降权**：立项名单/花名册的叙事主体就是"数量与结构"，
    # 参考报告画的正是「北京 272 项」而不是「北京 8.5 万元」。
    # 一刀切降权会让这类文档全部变成"金额求和"，与读者要的东西错位。
    if not val_col and not _is_roster(rs):
        sal *= 0.75
    unit = "" if val_col else _count_unit(rs)
    cats = [k[:16] for k, _ in items]
    data = [round(v, 2) for _, v in items]
    topk = min(5, len(items))
    top_share = sum(vals[:topk]) / max(total_all, 1e-9) * 100
    log_hint, log_note = _log_scale_hint(data)
    return Finding(
        kind="ranking",
        dim=col,
        title=(f"{col}分布（全 {len(items)} 类）" if not tail_merged
               else f"{col}分布（前 {len(items)} 名）")
              if not val_col else f"各{col}的{val_col}排名",
        claim=(
            # 未截断时优先用"梯队 + 断层 + 长尾"的段落；截断时长尾占比会算错，
            # 退回原来那句倍数描述。
            _tier_claim(col, cats, data, unit, total_all) if not tail_merged else ""
        ) or (
            f"「{col}」呈梯队分布：首位 {cats[0]}（{data[0]}{unit}）是中位水平的 {ratio:.1f} 倍，"
            f"前 {topk} 名合计占 {top_share:.1f}%；末位 {cats[-1]} 仅 {data[-1]}{unit}。"
            if not val_col else
            f"「{col}」的 {val_col} 差距明显：首位 {cats[0]}（{data[0]}{unit}）是中位水平的 "
            f"{ratio:.1f} 倍，前 {topk} 名合计占 {top_share:.1f}%。"
        ),
        salience=round(sal, 3),
        strength=_strength(sal),
        count_based=not val_col,
        chart={"type": _bar_orientation(cats), "unit": unit, "categories": cats,
               "series": [{"name": "数量" if not val_col else val_col, "data": data}],
               "log_hint": log_hint},
        table={"cols": [col, "数量" if not val_col else "数值", "占比%"],
               "rows": [[k, round(v, 2), round(v / max(total_all, 1e-9) * 100, 1)] for k, v in items]},
        basis=f"口径：按 {col} 分组{'计数' if not val_col else '对 ' + val_col + ' 求和'}，"
              f"降序{'全量展示' if not tail_merged else f'取前 {_RANK_TOP_N} 名，其余 {tail_merged} 类未列出'}"
              f"，共 {len(rs.rows)} 条记录" + (f"；{log_note}" if log_hint else ""),
    )


def _col_span(rs: RecordSet, col: str) -> float:
    """某数值列的极差（最大 − 最小）。同量纲内的绝对差距。"""
    vals = [to_num(r.get(col, "")) for r in rs.rows]
    vals = [v for v in vals if v is not None]
    return (max(vals) - min(vals)) if len(vals) >= 2 else 0.0


def _label_cols(rs: RecordSet) -> list[str]:
    """可以当「对象名」的列：行标签（项目 / 地区 / 企业…）。

    这类列每行都不同，`_profile` 会判成 id —— 对"分组计数"确实没用，
    但排行视角要的正是它：`采掘 25.4` 里的"采掘"就是主体。
    序号 / 编号是真标识，必须排除；行标签必须排除。
    """
    out: list[str] = []
    for c in rs.columns:
        if rs.types.get(c) not in ("id", "category"):
            continue
        if re.fullmatch(r"(序号|编号|行号|No\.?|no|id|ID|#)", c.strip()):
            continue
        if re.fullmatch(r"列\d+", c.strip()):
            continue                    # 表头没识别出来的占位列名，不可信
        if c in _SKIP_COLS or c == "原句":
            continue
        vals = [str(r.get(c, "")).strip() for r in rs.rows]
        vals = [v for v in vals if v and v not in _PLACEHOLDER]
        if len(set(vals)) < max(6, int(len(rs.rows) * 0.6)):
            continue                    # 重复太多 → 这是分组维度，交给 _f_ranking
        if sum(1 for v in vals if looks_numeric(v)) > len(vals) * 0.3:
            continue                    # 本身是数值串，不是名字
        out.append(c)
    return out[:2]


# 汇总行不是"对象"：`合 计` 永远排第一，把它放进排行等于什么都没说
_TOTAL_LABEL = re.compile(r"^(合\s*计|总\s*计|小\s*计|总\s*额|总\s*量)$")
# 中文文档的层级前缀：`其中：`、`一、`、`（一）` 是分组标记，不是名字的一部分
_LABEL_PREFIX = re.compile(r"^(其中\s*[:：]|[一二三四五六七八九十]+、|[（(][一二三四五六七八九十\d]+[）)]|\d+[.、])\s*")


def _clean_label(s: str) -> str:
    s = _LABEL_PREFIX.sub("", (s or "").strip())
    return re.sub(r"\s+", "", s)


def _mixed_units(rs: RecordSet) -> bool:
    """这一列数值是不是混着多种量纲？

    triples 记录集把万元、%、℃、百帕全都放进同一个「数值」列，量纲写在
    旁边的「单位」列里。对这样的列做排行会得出"中心最低气压 950 高于
    西北地区 7"这种结论 —— 数字都在，比较却没有意义。
    表格记录集不同：单位写在列名里（`环比涨跌幅（%）`），列内天然一致。
    """
    for ucol in ("单位", "unit"):
        if ucol not in rs.columns:
            continue
        units = {str(r.get(ucol, "")).strip() for r in rs.rows}
        units.discard("")
        if len(units) > 1:
            return True
    return False


def _f_value_rank(rs: RecordSet, label_col: str, val_col: str) -> Finding | None:
    """按度量值给对象排名：谁最高、谁最低。

    与 `_f_ranking` 的分工要说清楚，否则两张图会互相打架：

    * `_f_ranking` 排的是**分组计数/求和**，回答"谁被提得多、谁占得多"，
      衡量的是集中度，所以用"头部/中位"的倍数判显著；
    * 这里排的是**每一行自己的度量值**，回答"谁涨得最猛、谁跌得最狠"，
      衡量的是分化程度，所以用"极差 / 标准差"判显著。

    带正负的指标（涨跌幅、增速、盈亏）不能求和也不能算构成 ——
    −1.8% 和 +5.0% 加起来不是任何东西。这类数据的结论就是排行本身。
    旧版没有这个视角，PPI 这类"项目 × 多个涨跌幅"的表只能出三张
    "分布形态"，把最该说的一句话（谁最高、谁最低）漏掉了。
    """
    # 量纲必须列内一致，否则"比大小"没有意义
    if _mixed_units(rs):
        return None
    if re.fullmatch(r"列\d+", val_col.strip()) or re.fullmatch(r"列\d+", label_col.strip()):
        return None                     # 占位列名，连"在量什么"都不知道
    agg: dict[str, list[float]] = defaultdict(list)
    for r in rs.rows:
        lab = str(r.get(label_col, "")).strip()
        v = to_num(r.get(val_col, ""))
        if not lab or lab in _PLACEHOLDER or v is None:
            continue
        if _TOTAL_LABEL.match(lab):
            continue                    # 合计行不是对象
        lab = _clean_label(lab) or lab
        agg[lab].append(v)
    if len(agg) < 6:
        return None
    items = sorted(((k, round(sum(v) / len(v), 2)) for k, v in agg.items()),
                   key=lambda kv: -kv[1])
    vals = [v for _, v in items]
    span = vals[0] - vals[-1]
    if span <= 0:
        return None
    mean = sum(vals) / len(vals)
    sd = (sum((v - mean) ** 2 for v in vals) / len(vals)) ** 0.5
    if sd <= 0:
        return None
    z = span / sd
    if z < 1.5:
        return None                     # 极差不到 1.5 个标准差 → 排不出梯队，不值得出图
    sal = min(1.0, (z - 1.0) / 2.5) * _evidence_factor(len(rs.rows))
    if sal < 0.2:
        return None

    # 两端都要露：只取头部会漏掉"跌得最狠的"，而跌幅常常才是新闻点
    head_n, tail_n = min(10, len(items)), min(5, len(items))
    picked = items[:head_n] + [it for it in items[-tail_n:] if it not in items[:head_n]]
    cats = [k[:18] for k, _ in picked]
    data = [v for _, v in picked]
    n_pos = sum(1 for v in vals if v > 0)
    n_neg = sum(1 for v in vals if v < 0)
    hi, lo = items[0], items[-1]
    shown = "全量" if len(picked) >= len(items) else f"前 {head_n} 与末 {tail_n}"
    return Finding(
        kind="value_rank",
        dim=label_col,
        title=f"各{label_col}的{val_col}排行",
        claim=(
            f"「{val_col}」在 {len(items)} 个{label_col}间分化明显："
            f"{hi[0]} 最高（{hi[1]}），{lo[0]} 最低（{lo[1]}），极差 {span:.2f}"
            + (f"；{n_pos} 项为正、{n_neg} 项为负" if n_pos and n_neg else "")
            + "。"
        ),
        salience=round(sal, 3),
        strength=_strength(sal),
        chart={"type": "bar-diverging" if (n_pos and n_neg) else "bar-h",
               "unit": "", "categories": cats,
               "series": [{"name": val_col, "data": data}]},
        table={"cols": [label_col, val_col, "距均值"],
               "rows": [[k, round(v, 2), round(v - mean, 2)] for k, v in picked]},
        basis=f"口径：按「{label_col}」逐项取「{val_col}」均值，降序排列；"
              f"共 {len(items)} 项，展示{shown}；"
              f"均值 {mean:.2f}、极差 {span:.2f}（极差/标准差 = {z:.1f}）",
    )


def _f_subject_focus(rs: RecordSet) -> Finding | None:
    """「谁被反复计量」—— 主体参与图表选型的专门入口。

    为什么需要单独一个视角：主体列基数极高（几十到几百个各不相同的名字），
    会被 `_cat_cols` 的离散度闸门（唯一值/记录数 ≤ 0.6）挡在所有常规视角外面。
    于是"归位把主体改对了"这件事在报告里根本没有出口 —— 数据层改对、展示层看不到。

    这里绕开那个闸门，并且只走 T2 可计数口径（提及次数），不碰数值，
    因此跨量纲也安全，不会重蹈"把 56 米和 36 米相加"那种错。
    """
    if rs.source != "triples" or "主体" not in rs.columns:
        return None
    cnt: Counter[str] = Counter()
    for r in rs.rows:
        s = str(r.get("主体", "")).strip()
        if not s or s == "（未指明）":
            continue
        cnt[s] += 1
    if len(cnt) < 5:
        return None
    # 只保留被计量 2 次以上的主体：出现一次说明不了"这是文档持续关注的对象"
    rep = {k: v for k, v in cnt.items() if v >= 2}
    if len(rep) < 3:
        return None
    items = sorted(rep.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    total_rep = sum(rep.values())
    if items[0][1] < 3 or total_rep < 8:
        return None
    # 显著性 = 头部相对"其他被反复计量对象"的倍数，不是均匀度。
    # 曾用 (1 - _evenness)，在真实文档上几乎恒为 0：统计月报有 17~21 个各被计量
    # 2~6 次的对象，熵接近 1 → 判成"没有信号"，但"天然气产量/发电量各被计量 6 次、
    # 其余 2~3 次"恰恰是这份文档最该说的一件事。均匀度衡量的是"赢家通吃"，
    # 这里要衡量的是"头部比同侪高多少"，两者不是一回事。
    rest = [v for _, v in items[1:]]
    rest_mean = sum(rest) / max(len(rest), 1)
    head_ratio = items[0][1] / max(rest_mean, 1e-9)
    sal = _evidence_factor(total_rep) * max(0.0, min(1.0, (head_ratio - 1) / 2.0))
    if sal < 0.18:
        return None
    cats = [k[:18] for k, _ in items]
    data = [v for _, v in items]
    top_share = data[0] / max(total_rep, 1e-9) * 100
    return Finding(
        kind="subject",
        dim="主体",
        title=f"被反复计量的对象（前 {len(items)}）",
        claim=(
            f"文档反复计量的对象明显集中：{cats[0]} 被计量 {data[0]} 次（占被反复计量对象的 "
            f"{top_share:.1f}%），是第 {len(items)} 位 {cats[-1]}（{data[-1]} 次）的 "
            f"{data[0]/max(data[-1],1e-9):.1f} 倍；共 {len(cnt)} 个不同对象，"
            f"其中 {len(rep)} 个被计量 2 次以上。"
        ),
        salience=round(sal, 3),
        strength=_strength(sal),
        chart={"type": "bar-h", "unit": "次", "categories": cats,
               "series": [{"name": "被计量次数", "data": data}]},
        table={"cols": ["主体", "被计量次数", "占比%"],
               "rows": [[k, v, round(v / max(total_rep, 1e-9) * 100, 1)] for k, v in items]},
        basis=(f"口径：按主体计数（T2 可计数，未对数值做任何运算）；"
               f"只显示被计量 ≥2 次的 {len(rep)} 个对象，共 {total_rep} 条事实；"
               f"「（未指明）」不计入"),
    )


def _is_even_buckets(cats: list[str]) -> bool:
    """横轴是不是系统**按位置切出来的等宽区间桶**（`0-10%`、`10-20%` …）。

    这类轴不是文档里的观测值，而是本项目自己的分桶器产物：把句子按在全文中的
    位置均分成十份。在它上面做**计数**趋势是同义反复 —— 分桶时本来就差不多
    每桶一样多，再画一条"记录数随进度的变化"必然近似平线，末桶的高点只是
    取整与边界效应。实测简历型公示上它写成「持续上升：从 4 到 8，首尾变动
    +100%」，读者会以为文档后半段在加速产出，其实是十个桶里前九个各装了
    3 条、最后一个装了 8 条。

    判据只认形态（等宽 + 对齐同一网格），不认列名：`一期/二期/三期` 这种原文里
    真有的阶段不受影响，`2021/2022` 也不受影响。

    注意**不能要求各桶首尾相连**：短文档里某个十分位一条句子都没有时，那一桶
    根本不会出现在分组结果里（实测 12 条句子的文档只剩 8 个桶，缺 10-20% 与
    60-70%）。要求连续会把这类文档全放过。改成"同宽 + 下界都是宽度的整数倍"，
    缺桶照样认得出。
    """
    if len(cats) < 3:
        return False
    spans: list[tuple[float, float]] = []
    for c in cats:
        m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*[-~—]\s*(-?\d+(?:\.\d+)?)\s*%?\s*$",
                     str(c))
        if not m:
            return False
        spans.append((float(m.group(1)), float(m.group(2))))
    widths = {round(hi - lo, 6) for lo, hi in spans}
    if len(widths) != 1:
        return False
    w = widths.pop()
    if w <= 0:
        return False
    # 每个桶的下界都落在同一个网格上（0,10,20… / 0,5,10…），说明它们是
    # 同一套等分规则切出来的；原文里随手写的区间极少这么规整。
    return all(abs(round(lo / w) * w - lo) < 1e-9 for lo, _ in spans)


def _degenerate_values(vals: list[float]) -> bool:
    """值域是否退化到"一条直线加一两个点"。

    两条判据，任一命中就算退化：

    ① **众数占比 ≥70%**。实测简历型公示的「情感分随进度」是 0.19、0、0、…、0
       —— 十个桶九个是 0，结论却写成"呈持续下滑，首尾变动 -100.0%"。
       原阈值是 80%，但体育评论那份是 29/39 = 74% 为 0，正好漏过去，
       照样出图并写"持续上升 +59.4%"。70% 是"绝大多数点重合"的下界。

    ② **变异系数 <0.15 且极差 <1e-9 的相对量级**。一条几乎水平的线，
       即使不满足①（比如两个值交替），首尾对比也没有信息量。

    判据只看取值分布，不看是什么指标：真正的趋势线不会七成的点重合。
    """
    if not vals:
        return True
    top = Counter(vals).most_common(1)[0][1]
    if top >= len(vals) * 0.7:
        return True
    mean = sum(vals) / len(vals)
    if abs(mean) > 1e-9:
        var = sum((v - mean) ** 2 for v in vals) / len(vals)
        if (var ** 0.5) / abs(mean) < 0.15 and max(vals) - min(vals) < abs(mean) * 0.5:
            return True
    return False


def _period_key(item: tuple[str, float]) -> tuple[float, str]:
    """时期排序键：能解析成年份就按数值排，否则退回字符串。

    纯字符串排序会把 "366" 排在 "1900" 后面、"9" 排在 "10" 后面，
    历史纪年与月份一旦混进来，趋势线的方向就是错的。
    """
    k = item[0]
    m = re.search(r"(-?\d{1,4})(?:[-/年](\d{1,2}))?", k)
    if m:
        return (float(m.group(1)) + (int(m.group(2) or 0) - 1) / 12.0, k)
    return (float("inf"), k)


def _timeline_premise(rs: RecordSet, tcol: str) -> bool:
    """时期型视角（trend / growth）的**共同前提**：这条时期轴到底是不是时间轴。

    判据只看记录集结构，不写领域词表。

    **名册判据（本轮新增，取代原来"计数口径才查"的写法）**：
    当「主体」和时期**两条轴都近乎逐行唯一**时（去重后各 ≥70% 行数），每行都是
    一个独立个体、时期只是它自己的属性。按时期聚合得到的是一张横截面统计，
    不是时间序列 —— 这时候画"趋势"或"环比增速"，图上每个点都是另一个人。

    简历型公示正是这个形状：4 行事实、4 个出生年月、3 个主体。原来只在
    `val_col is None` 时查这一条，伪时间线「记录数随时期的变化」被挡住后，
    **立刻从 growth 视角绕了回来**：「数值的环比增速变化：从 1971-02 的 -50.0%
    到 1975-11 的 +100.0%」—— 这次 val_col 是「数值」列不为空，闸门根本没生效。

    两个坑都踩过：
    ① 只看 `val_col is None` → growth 从另一边绕进来；
    ② 只看"每个主体恰好出现一次" → 这里 `湘西自治州` 出现两次（主体抽取把
       单位当成了人，3 个主体对应 4 个人），严格判据于是放行。**判据要容忍
       抽取噪声，所以用比例不用"恰好一次"。**
    反过来，只要时期有重复（"项目A 2021 投资5亿 / 项目B 2021 投资3亿"），
    时期就是真正的分组轴，即使主体各不相同也照常放行 —— 按年汇总投资额是有
    意义的。这就是为什么必须两条轴一起看，而不是只看主体。

    另一条独立前提：事件时间线的事件类别要有区分度。全是「其他事项」时说明
    分类器什么都没认出来，那条线只是一串日期。
    """
    cols = rs.columns or []
    if "主体" in cols:
        subj: list[str] = []
        per: list[str] = []
        for r in rs.rows:
            k = str(r.get("主体") or "").strip()
            if k:
                subj.append(k)
            p = str(r.get(tcol) or "").strip()
            if p:
                per.append(p)
        if subj and per:
            subj_ratio = len(set(subj)) / len(subj)
            per_ratio = len(set(per)) / len(per)
            if subj_ratio >= 0.7 and per_ratio >= 0.7:
                return False
    elif _label_cols(rs):
        # **表格型的名册没有「主体」列**，行标签就是主体（项目名称/姓名/地区）。
        # 只认「主体」会让这条路从旁边绕过去：实测一份 8 个项目的 Excel 清单
        # 出了「预算金额的环比增速变化」—— 那是把 8 个独立项目当成 8 个时间点，
        # 每"一期"就是另一个项目，增速没有任何意义。
        # 判据仍然只看向比例，不看列名：时期近乎逐行唯一 + 存在行标签 = 横截面。
        per = [str(r.get(tcol) or "").strip() for r in rs.rows]
        per = [p for p in per if p]
        if per and len(set(per)) / len(per) >= 0.7:
            return False
    if rs.source == "text-events":
        kinds = {str(r.get("事件类别") or "").strip() for r in rs.rows}
        kinds.discard("")
        if len(kinds) < 2:
            return False
    return True


def _f_trend(rs: RecordSet, tcol: str, val_col: str | None) -> Finding | None:
    if not _timeline_premise(rs, tcol):
        return None
    if val_col:
        sums, samples = _group_avg(rs, tcol, val_col)
    else:
        sums, samples = _group_sum(rs, tcol, None)
    if len(sums) < 3:
        return None
    if val_col and sum(samples.values()) < len(sums) * 1.5:
        return None                        # 多数时间点不足 2 个样本，均值不可靠
    items = sorted(sums.items(), key=_period_key)
    cats = [k for k, _ in items]
    # 计数型趋势不能落在系统自切的等宽桶上（见 `_is_even_buckets`）：
    # 分桶方式决定了各桶条数，再画"记录数随 X 的变化"就是把分桶器画出来。
    # 均值型趋势不受此限 —— "情感分随文档推进怎么变"是有意义的分析。
    if val_col is None and _is_even_buckets(cats):
        return None
    vals = [round(v, 2) for _, v in items]
    # 值域退化：这条"曲线"其实是一条直线加一两个点，形状不由趋势决定。
    # 名单按年份计数除外：连续三年数量相同也是结论（「总体持平」），
    # 读者要的就是立项量随年份怎么走，不是只要大起大落。
    if _degenerate_values(vals) and not (_is_roster(rs) and val_col is None):
        return None
    first, last = vals[0], vals[-1]
    if first <= 0:
        return None
    growth = (last - first) / first * 100
    rise = [i for i in range(1, len(vals)) if vals[i] > vals[i - 1]]
    monotonic = len(rise) >= (len(vals) - 1) * 0.7 or len(rise) <= (len(vals) - 1) * 0.3
    sal = (0.4 + 0.6 * min(1, abs(growth) / 100)) * _evidence_factor(len(rs.rows)) \
        * (1.0 if monotonic else 0.75)
    if sal < 0.2:
        return None
    peak_i = vals.index(max(vals))
    if peak_i == len(vals) - 1 and growth > 5:
        direction = "持续上升"
    elif peak_i == 0 and growth < -5:
        direction = "持续下滑"
    elif growth > 5:
        direction = "总体上升但已过峰值"
    elif growth < -5:
        direction = "总体下降"
    else:
        direction = "总体持平"
    tail = ""
    if peak_i < len(vals) - 1:
        drop = (vals[-1] - max(vals)) / max(vals) * 100
        tail = f"；自峰值回落 {abs(drop):.1f}%"
    metric = val_col or "记录数"
    return Finding(
        kind="trend",
        dim=tcol,
        title=f"{metric}随{tcol}的变化",
        claim=(
            f"「{metric}」在{tcol}上呈{direction}：从 {cats[0]} 的 {first} 到 {cats[-1]} 的 {last}，"
            f"首尾变动 {growth:+.1f}%；峰值出现在 {cats[peak_i]}（{max(vals)}）{tail}。"
        ),
        salience=round(sal, 3),
        strength=_strength(sal),
        chart={"type": "line", "unit": "" if val_col else _count_unit(rs), "categories": cats,
               "series": [{"name": "数量" if not val_col else val_col, "data": vals}]},
        table={"cols": [tcol, "数值"], "rows": [[c, v] for c, v in zip(cats, vals)]},
        basis=f"口径：按 {tcol} 排序后{'计数' if not val_col else '对 ' + val_col + ' 取均值'}，共 {len(cats)} 个时间点",
    )


def _f_growth(rs: RecordSet, tcol: str, val_col: str | None) -> Finding | None:
    """增速视角：环比增速 + 当期值，回答"增长是在加速还是减速"。

    trend 只说"量怎么变"，说不出"变化的快慢还在变"。而后者常常才是结论所在：
    总量连年上升、增速却从 +50% 掉到 +8%，只看折线会得出"形势一片大好"。
    参照的立项分析报告全是单年横截面，完全没有这个维度——这是可以超越它的地方。

    图表是「增速柱（零轴分界）+ 当期值折线（次轴）」的双轴组合：
    单画增速柱会丢掉量级参照，单画折线又回到 trend。两根轴都标了名字与单位。

    不达标不出图：
      0. 前提：这条时期轴得真是时间轴（见 `_timeline_premise`）。名册型的
         "时期"是出生年月、主体各不相同，算环比等于把"这几个人分别哪年生的"
         当成增长率 —— 从 trend 视角挡住的伪图，growth 会从另一边绕进来。
      1. 基期必须为正：环比要用上期做分母，上期为 0 或缺失则该段无意义
      2. 至少 2 个可算的增速区间；若不足 3 个，则必须有正负反转（拐点是强信号）
      3. 增速要有分化：有正有负，或极差 ≥25 个百分点。
         增速几乎恒定时折线已经说清楚了，再画一张就是同义反复。
    """
    if not _timeline_premise(rs, tcol):
        return None
    if val_col:
        sums, samples = _group_avg(rs, tcol, val_col)
    else:
        sums, samples = _group_sum(rs, tcol, None)
    if len(sums) < 3:
        return None
    # 增速对"单点噪声"比趋势敏感得多：某期只有 1 条记录、别的期有 15 条时，
    # 两期的均值不可比，算出来的 +300% 只是抽样波动，不是变化率的变化。
    # 例外：每期都恰好 1 条时那是逐期观测的时序表（一行就是一个时期的值），
    # 不存在抽样问题，照常算。
    if val_col and not (min(samples.values()) >= 2 or max(samples.values()) <= 1):
        return None
    if not val_col and min(sums.values()) < 3:
        return None                        # 计数口径下某期只有 1~2 条，增速无意义
    items = sorted(sums.items(), key=_period_key)
    cats = [k for k, _ in items]
    # 等宽桶上不算增速（与 `_f_trend` 的计数闸门同源，见 `_is_even_buckets`）。
    # 调用方本来就用 `_real_time_cols` 把分桶轴排除在外，但那是**调用约定**，
    # 不是函数自身的保证 —— 夹具测试直接调这个函数时就漏了。防御放在函数里。
    if _is_even_buckets(cats):
        return None
    vals = [round(v, 2) for _, v in items]
    # 第一期没有"上期"，增速置空（图上不画柱，折线仍从第一期起）
    rates: list[float | None] = [None]
    for i in range(1, len(vals)):
        prev = vals[i - 1]
        if prev is None or prev <= 0:
            return None
        rates.append(round((vals[i] - prev) / prev * 100, 1))
    r = [x for x in rates[1:] if x is not None]
    if len(r) < 2:
        return None
    pos = [x for x in r if x > 0]
    neg = [x for x in r if x < 0]
    spread = max(r) - min(r)
    has_turn = bool(pos) and bool(neg)
    if len(r) < 3 and not has_turn:
        return None
    if has_turn:
        sal = min(1.0, 0.45 + spread / 120.0)
    else:
        if spread < 25:
            return None
        # 极差 25pp 起步给 0.35：增速从 +38% 一步步掉到 +3% 这种，
        # 即使没有正负反转，也是"增长在减速"的明确信号
        sal = min(0.95, 0.35 + spread / 90.0)
    sal *= _evidence_factor(len(rs.rows))
    if sal < 0.2:
        return None
    i_max = r.index(max(r)) + 1
    i_min = r.index(min(r)) + 1
    decel = all(r[i] <= r[i - 1] for i in range(1, len(r)))
    accel = all(r[i] >= r[i - 1] for i in range(1, len(r)))
    if has_turn:
        shape = "增速出现正负反转"
    elif decel:
        shape = "增速逐期回落"
    elif accel:
        shape = "增速逐期走高"
    else:
        shape = "增速波动明显"
    metric = val_col or "记录数"
    unit = "" if val_col else _count_unit(rs)
    return Finding(
        kind="growth",
        dim=tcol,
        title=f"{metric}的环比增速变化",
        claim=(
            f"「{metric}」在{tcol}上{shape}：从 {cats[1]} 的 {r[0]:+.1f}% 到 {cats[-1]} 的 {r[-1]:+.1f}%，"
            f"最高 {max(r):+.1f}%（{cats[i_max]}）、最低 {min(r):+.1f}%（{cats[i_min]}），"
            f"极差 {spread:.1f} 个百分点；同期总量由 {vals[0]} 变为 {vals[-1]}。"
        ),
        salience=round(sal, 3),
        strength=_strength(sal),
        chart={"type": "bar-growth", "unit": "%", "unit2": unit, "categories": cats,
               "series": [{"name": "环比增速", "data": rates},
                          {"name": val_col or "记录数", "data": vals}]},
        table={"cols": [tcol, "当期值", "环比增速%"],
               "rows": [[cats[i], vals[i], rates[i]] for i in range(len(cats))]},
        basis=(f"口径：按 {tcol} 排序后{'计数' if not val_col else '对 ' + val_col + ' 取均值'}，"
               f"环比增速 =（本期 − 上期）/ 上期 × 100%，共 {len(r)} 个可比区间；"
               f"增速为 0 时按零轴处理"),
        count_based=not val_col,
    )


def _is_derived(rs: RecordSet, c1: str, c2: str) -> bool:
    """判断两列是否存在函数依赖（一个决定另一个）。

    「情感」与「情感分」、「实体」与「实体类型」就是这种关系：
    知道其中一个就必然知道另一个，列联表的卡方必然极大，
    但那只是同义反复，不是发现 —— 这类组合一律不出交叉图。
    """
    fwd: dict[str, set] = defaultdict(set)
    bwd: dict[str, set] = defaultdict(set)
    for r in rs.rows:
        a, b = str(r.get(c1, "")).strip(), str(r.get(c2, "")).strip()
        if a and b:
            fwd[a].add(b)
            bwd[b].add(a)
    if not fwd:
        return True
    if all(len(v) == 1 for v in fwd.values()) or all(len(v) == 1 for v in bwd.values()):
        return True
    # 还有一种函数依赖逃过了上面那条：当两列**共享值域**时，
    # 它们描述的其实是同一件事，交叉出来是一条对角线 + 一堆空行。
    # 典型是「指标」与「单位」——指标叫"占比(%)"时单位必然也是"占比(%)"，
    # 卡方照样很大（其实是近乎对角），但那不是发现，是同义反复。
    sa = set(fwd)
    sb = set(bwd)
    if sa and sb and len(sa & sb) / max(len(sa), len(sb)) >= 0.6:
        return True
    return False


def _f_stacked(rs: RecordSet, row_col: str, seg_col: str) -> Finding | None:
    """总量排序 + 内部结构：横向堆叠条形。

    与交叉热力图回答的不是同一个问题：热力图看"哪个格子异常密"，
    堆叠条形看"谁的总量大、而且它的内部结构和别人不一样"。
    参照报告里"各单位立项数"如果再按项目类别拆开，就是这张图。

    关键判据是**构成必须有真实差异**：若各组的内部结构比例几乎一致，
    堆叠出来就是一堆等比色块——读的人只会看到长度差，色块全是噪声。
    这种情形直接不出图（与 _is_derived 同类的"不做同义反复"纪律）。
    """
    rows_k = sorted({str(r.get(row_col, "")).strip()
                     for r in rs.rows if str(r.get(row_col, "")).strip()})
    segs_k = sorted({str(r.get(seg_col, "")).strip()
                     for r in rs.rows if str(r.get(seg_col, "")).strip()})
    if _is_derived(rs, row_col, seg_col):
        return None
    if not (3 <= len(rows_k) <= 12 and 2 <= len(segs_k) <= 6):
        return None
    total: Counter = Counter()
    mat: dict[str, Counter] = defaultdict(Counter)
    for r in rs.rows:
        a = str(r.get(row_col, "")).strip()
        b = str(r.get(seg_col, "")).strip()
        if a and b and a not in _PLACEHOLDER and b not in _PLACEHOLDER:
            mat[a][b] += 1
            total[a] += 1
    rows_k = [k for k in rows_k if total.get(k, 0) > 0]
    if len(rows_k) < 3 or sum(total.values()) < 12:
        return None
    segs_k = [s for s in segs_k if sum(mat[a][s] for a in rows_k) > 0]
    if len(segs_k) < 2:
        return None

    # 构成是比例：每组样本太少时比例本身不稳定 —— 只有 1 条的组，构成必然是
    # 0/1，与整体构成的偏差天然接近 1，偏离度会被小样本系统性抬高，
    # 于是"总量 2 条的组"也能拿 sal=1.0 排到第一（实测：全新统计局文档上
    # 出现过"总量最大的是 加值（3 条）"这种图）。要求平均每组 ≥3 条、
    # 且总量最大的组 ≥4 条，否则这张图读的其实是抽样噪声。
    if sum(total.values()) < 3 * len(rows_k) or max(total.values()) < 4:
        return None

    # 整体构成（各段占比）作为比较基准
    grand = sum(total.values())
    base = [sum(mat[a][s] for a in rows_k) / grand for s in segs_k]
    # 每组的构成与整体构成的平均绝对偏差 → 结构差异度
    devs = []
    for a in rows_k:
        n = total[a]
        devs.append(sum(abs(mat[a][s] / n - base[j]) for j, s in enumerate(segs_k)) / 2)
    dev = sum(devs) / len(devs)
    if dev < 0.10:          # 各组结构几乎一致 → 堆叠只是等比色块，不出图
        return None

    items = sorted(total.items(), key=lambda kv: -kv[1])
    cats = [k[:16] for k, _ in items]
    series = [{"name": s[:12], "data": [mat[k][s] for k, _ in items]}
              for s in segs_k]
    # 结构最特别的那两组：与整体构成偏差最大的
    order_dev = sorted(zip(cats, devs), key=lambda x: -x[1])
    top2 = [x[0] for x in order_dev[:2]]
    sal = min(1.0, dev * 2.2) * _evidence_factor(grand) \
        * (0.6 + 0.4 * min(1, len(rows_k) / 8))
    if sal < 0.22:
        return None
    return Finding(
        kind="stacked",
        dim=f"{row_col}×{seg_col}",
        title=f"各{row_col}的{seg_col}构成",
        claim=(
            f"按「{row_col}」分组看内部{seg_col}构成：各组结构差异明显"
            f"（与整体构成的平均偏离 {dev*100:.0f}%）；{top2[0]} 的构成最特殊，"
            f"{'、'.join(top2[:2])} 与其他组明显不同。总量最大的是 {cats[0]}（{items[0][1]} 条）。"
        ),
        salience=round(sal, 3),
        strength=_strength(sal),
        count_based=True,
        chart={"type": "bar-h-stack", "unit": _count_unit(rs), "categories": cats,
               "series": series},
        table={"cols": [row_col] + [s["name"] for s in series] + ["合计"],
               "rows": [[k] + [mat[k][s["name"]] for s in series] + [total[k]]
                       for k, _ in items]},
        basis=f"口径：{row_col} × {seg_col} 列联计数，按总量降序；"
              f"结构偏离度 {dev*100:.0f}%（各组构成与整体构成的平均绝对偏差），"
              f"共 {grand} 条记录",
    )


def _f_cross(rs: RecordSet, c1: str, c2: str) -> Finding | None:
    if c1 == c2:
        return None
    # 占位符必须排除：主体识别不足时"（未指明）"能占掉六成记录，
    # 把它当一类放进列联表，卡方与残差全被这一格主导，
    # 结论变成"未指明的记录在增长指标上偏多"这种同义反复。
    # （_cat_cols / _f_ranking / _f_stacked 都已排除，这里漏了。）
    keys1 = sorted({str(r.get(c1, "")).strip() for r in rs.rows
                    if str(r.get(c1, "")).strip()
                    and str(r.get(c1, "")).strip() not in _PLACEHOLDER})
    keys2 = sorted({str(r.get(c2, "")).strip() for r in rs.rows
                    if str(r.get(c2, "")).strip()
                    and str(r.get(c2, "")).strip() not in _PLACEHOLDER})
    if _is_derived(rs, c1, c2):
        return None
    if not (2 <= len(keys1) <= 12 and 2 <= len(keys2) <= 12):
        return None
    idx1 = {k: i for i, k in enumerate(keys1)}
    idx2 = {k: i for i, k in enumerate(keys2)}
    mat = [[0] * len(keys2) for _ in keys1]
    for r in rs.rows:
        a, b = str(r.get(c1, "")).strip(), str(r.get(c2, "")).strip()
        if a in idx1 and b in idx2:
            mat[idx1[a]][idx2[b]] += 1
    total = sum(sum(row) for row in mat)
    if total < 6:
        return None
    rowsum = [sum(r) for r in mat]
    colsum = [sum(mat[i][j] for i in range(len(keys1))) for j in range(len(keys2))]
    # 卡方：判断两维度是否独立
    chi2 = 0.0
    for i in range(len(keys1)):
        for j in range(len(keys2)):
            e = rowsum[i] * colsum[j] / total
            if e > 0:
                chi2 += (mat[i][j] - e) ** 2 / e
    df = (len(keys1) - 1) * (len(keys2) - 1)
    # 条件占比差：最能说明"关联在哪"的可读指标
    best = (0.0, "", "")
    for i in range(len(keys1)):
        if rowsum[i] < 2:
            continue
        for j in range(len(keys2)):
            p = mat[i][j] / rowsum[i]
            base = colsum[j] / total
            if p - base > best[0] and mat[i][j] >= 2:
                best = (p - base, keys1[i][:14], keys2[j][:14])
    norm_chi = min(1.0, chi2 / max(1.0, df * 4))
    sal = (0.55 * norm_chi + 0.45 * min(1.0, best[0] * 2.5)) * _evidence_factor(total)
    if sal < 0.22:
        return None

    # 调整残差：卡方只能说"两维度不独立"，说不出"哪一对组合异常"。
    # 残差把每个格子与"若独立应当有多少"比较，|r|>1.96 即这一格显著偏高/偏低。
    # 期望值太小的格子残差不可靠（<3 时不做判断），这是列联分析的通行门槛。
    resid = [[0.0] * len(keys2) for _ in keys1]
    for i in range(len(keys1)):
        for j in range(len(keys2)):
            e = rowsum[i] * colsum[j] / total
            if e >= 3:
                var = e * (1 - rowsum[i] / total) * (1 - colsum[j] / total)
                if var > 0:
                    resid[i][j] = (mat[i][j] - e) / math.sqrt(var)
    hi_r = lo_r = None
    for i in range(len(keys1)):
        for j in range(len(keys2)):
            v = resid[i][j]
            if hi_r is None or v > hi_r[0]:
                hi_r = (v, keys1[i][:14], keys2[j][:14], mat[i][j],
                        rowsum[i] * colsum[j] / total)
            if lo_r is None or v < lo_r[0]:
                lo_r = (v, keys1[i][:14], keys2[j][:14], mat[i][j],
                        rowsum[i] * colsum[j] / total)
    parts = [f"「{c1}」与「{c2}」存在结构差异（χ²={chi2:.1f}，df={df}，归一化 {norm_chi:.2f}）"]
    if best[0] > 0.02:
        parts.append(f"{best[1]} 在 {best[2]} 上的占比比整体水平高 {(best[0]*100):.1f} 个百分点")
    if hi_r and hi_r[0] >= 1.96:
        parts.append(f"显著高于独立预期的组合是「{hi_r[1]} × {hi_r[2]}」"
                     f"（实际 {hi_r[3]} 条 / 预期 {hi_r[4]:.1f} 条，残差 {hi_r[0]:+.1f}）")
    if lo_r and lo_r[0] <= -1.96:
        parts.append(f"显著低于预期的是「{lo_r[1]} × {lo_r[2]}」"
                     f"（实际 {lo_r[3]} 条 / 预期 {lo_r[4]:.1f} 条，残差 {lo_r[0]:+.1f}）")
    return Finding(
        kind="cross",
        dim=f"{c1}×{c2}",
        title=f"{c1} × {c2} 交叉分布",
        claim="；".join(parts) + "。",
        salience=round(sal, 3),
        strength=_strength(sal),
        count_based=True,
        chart={"type": "heatmap", "unit": _count_unit(rs), "x": [k[:12] for k in keys2],
               "y": [k[:12] for k in keys1],
               "data": [[j, i, mat[i][j]] for i in range(len(keys1)) for j in range(len(keys2))],
               "resid": [[j, i, round(resid[i][j], 2)]
                         for i in range(len(keys1)) for j in range(len(keys2))],
               "expect": [[j, i, round(rowsum[i] * colsum[j] / total, 1)]
                          for i in range(len(keys1)) for j in range(len(keys2))]},
        table={"cols": [c1] + [k[:10] for k in keys2],
               "rows": [[keys1[i][:14]] + mat[i] for i in range(len(keys1))]},
        basis=f"口径：{c1} × {c2} 列联计数，共 {total} 条有效记录；"
              f"卡方越大说明两维度越不独立；格内残差 =（实际 − 独立预期）/ 标准误，"
              f"|残差| ≥ 1.96 表示该格显著偏离预期（预期值 < 3 的格不做判断）",
    )


def _f_distribution(rs: RecordSet, col: str) -> Finding | None:
    vals = [to_num(r.get(col, "")) for r in rs.rows]
    vals = [v for v in vals if v is not None]
    if len(vals) < 15:
        return None
    lo, hi = min(vals), max(vals)
    if hi <= lo:
        return None
    nb = min(8, max(4, int(math.sqrt(len(vals)))))
    width = (hi - lo) / nb
    bins = [0] * nb
    for v in vals:
        i = min(nb - 1, int((v - lo) / width))
        bins[i] += 1
    mean = sum(vals) / len(vals)
    var = sum((v - mean) ** 2 for v in vals) / len(vals)
    sd = math.sqrt(var)
    skew = (sum((v - mean) ** 3 for v in vals) / len(vals)) / (sd ** 3) if sd > 0 else 0
    peak = bins.index(max(bins))
    # 峰值桶占比过高 = 这个指标在这份文档里几乎不变。
    # 画出来是一根柱子加一条尾巴，读者拿不到任何分布信息，
    # 而结论会写成「取值集中在 0~0 区间（29/39 条，74%）」——
    # 那是用一张图说"大家都一样"，属于**图表的空转**。
    # 实测体育评论的「情感分」：39 条里 29 条恰好是 0，
    # 因为这类文本的情绪是叙事性的，不是评价性的，情感词典在这里本就失效。
    if bins[peak] >= len(vals) * 0.7:
        return None
    cv = sd / mean if mean else 0
    sal = (0.5 * min(1, abs(skew) / 1.5) + 0.5 * min(1, cv)) * _evidence_factor(len(vals))
    if sal < 0.2:
        return None
    # 形态层折减：这张图讲的是"这批数值长什么样"（偏度/变异系数），
    # 不是"文档讲了什么"。它的显著性只由偏度与离散度决定，
    # 而**任何带长尾的数值列都会饱和到 1.0**（实测偏度 5.45 → sal 1.0），
    # 与内容层视角的打分不是一套标定，直接比大小会让它压过主体排名、
    # 集中度这些真正的内容结论（实测 11 份全新文档里 5 份的第一名是它）。
    # 与 derived（T3 编码 ×0.85）同一思路：证据层级不同，就按层级折减。
    sal *= 0.75
    labels = [f"{lo + i*width:.0f}~{lo + (i+1)*width:.0f}" for i in range(nb)]
    shape = "右偏（长尾在高端）" if skew > 0.5 else ("左偏" if skew < -0.5 else "近似对称")
    return Finding(
        kind="distribution",
        dim=col,
        title=f"{col}分布形态",
        claim=(
            f"「{col}」取值集中在 {labels[peak]} 区间（{bins[peak]}/{len(vals)} 条，"
            f"{bins[peak]/len(vals)*100:.0f}%）；均值 {mean:.1f}、标准差 {sd:.1f}、"
            f"变异系数 {cv:.2f}，分布{shape}（偏度 {skew:+.2f}）。"
        ),
        salience=round(sal, 3),
        strength=_strength(sal),
        chart={"type": "histogram", "unit": "", "categories": labels,
               "series": [{"name": "记录数", "data": bins}]},
        table={"cols": ["区间", "记录数", "占比%"],
               "rows": [[labels[i], bins[i], round(bins[i] / len(vals) * 100, 1)] for i in range(nb)]},
        basis=f"口径：{col} 的 {len(vals)} 个数值按等宽分 {nb} 组；变异系数=标准差/均值",
    )


def _f_pareto(rs: RecordSet, col: str, val_col: str | None) -> Finding | None:
    sums, _ = _group_sum(rs, col, val_col)
    if not (5 <= len(sums) <= _PARETO_MAX_CATS):
        return None
    # 跨数量级时不出帕累托：它的柱子用的是线性轴，尾部类别照样被压成一条线，
    # "累计占比"折线虽不受影响，但柱子本身已经失真。这种情况下交给排名图——
    # 排名图可以切对数刻度，柱长仍能读出量级差（判据与 _log_scale_hint 同一套）。
    if _log_scale_hint([v for _, v in sums.items()])[0]:
        return None
    if len(rs.rows) / len(sums) < 1.3:      # 每类平均不到 1.3 条 → 是标识列不是维度
        return None
    items = sorted(sums.items(), key=lambda kv: -kv[1])
    total = sum(v for _, v in items)
    if total <= 0:
        return None
    if val_col and _has_negative(sums):
        return None                        # 同上：负数进累计占比会让折线非单调
    cum, acc = [], 0.0
    for _, v in items:
        acc += v
        cum.append(round(acc / total * 100, 1))
    k = len(items)
    half = next((i + 1 for i, c in enumerate(cum) if c >= 50), k)
    share_half = half / k
    sal = (1 - share_half) * 1.2 * _evidence_factor(len(rs.rows))
    if share_half > 0.45 or sal < 0.25:   # 超过 45% 的类别才贡献一半 → 不集中，不值得出图
        return None
    cats = [x[:16] for x, _ in items]
    vals = [round(v, 2) for _, v in items]
    return Finding(
        kind="pareto",
        dim=col,
        # 两种口径的标题必须不同：去重按 (视角, 标题) 合并，同名会让计数版直接消失
        title=(f"{col}集中度（帕累托）" if not val_col
               else f"{col}集中度（帕累托 · 按{val_col}）"),
        claim=(
            f"「{col}」高度集中：{half}/{k} 个类别贡献了 50% 的总量（占全部类别的 "
            f"{share_half*100:.0f}%）；前三位累计 {cum[2] if k >= 3 else cum[-1]:.1f}%。"
        ),
        salience=round(sal, 3),
        strength=_strength(sal),
        count_based=not val_col,
        chart={"type": "pareto", "unit": "" if val_col else _count_unit(rs), "categories": cats,
               "values": vals, "cum": cum, "count_based": not val_col},
        table={"cols": [col, "数值", "累计占比%"],
               "rows": [[cats[i], vals[i], cum[i]] for i in range(k)]},
        basis=f"口径：按 {col} 降序累计；分类别数 {k}，用于判断头部贡献",
    )


def _f_contrast(rs: RecordSet, col: str, val_col: str) -> Finding | None:
    """分组对比：按类别列求数值列的均值，看组间差异。"""
    agg: dict[str, list[float]] = defaultdict(list)
    for r in rs.rows:
        k = str(r.get(col, "")).strip()
        v = to_num(r.get(val_col, ""))
        if k and k not in _PLACEHOLDER and v is not None:
            agg[k].append(v)
    if len(agg) < 3:
        return None
    # 每组只有 1 条样本时"均值"就是原值，不构成对比，直接不出图
    if sum(len(v) for v in agg.values()) / len(agg) < 2:
        return None
    means = {k: sum(v) / len(v) for k, v in agg.items()}
    items = sorted(means.items(), key=lambda kv: -kv[1])
    mv = [v for _, v in items]
    if mv[-1] <= 0 or mv[0] / mv[-1] < 1.8:
        return None
    sal = min(1, (mv[0] / mv[-1] - 1) / 4) * _evidence_factor(sum(len(v) for v in agg.values()))
    if sal < 0.22:
        return None
    cats = [k[:16] for k, _ in items][:10]
    data = [round(means[k], 2) for k, _ in items][:10]
    log_hint, log_note = _log_scale_hint(data)
    return Finding(
        kind="contrast",
        dim=col,
        title=f"各{col}的{val_col}对比",
        claim=(
            f"按「{col}」分组看{val_col}：{cats[0]} 最高（{data[0]}），{cats[-1]} 最低（{data[-1]}），"
            f"组间极差 {data[0]/max(data[-1],1e-9):.1f} 倍，差异明显。"
        ),
        salience=round(sal, 3),
        strength=_strength(sal),
        chart={"type": "bar-v", "unit": "", "categories": cats,
               "series": [{"name": f"{val_col}均值", "data": data}],
               "log_hint": log_hint},
        table={"cols": [col, f"{val_col}均值", "样本数"],
               "rows": [[k, round(v, 2), len(agg[k])] for k, v in items][:10]},
        basis=f"口径：按 {col} 分组对 {val_col} 取算术平均，组样本数见表格"
              + (f"；{log_note}" if log_hint else ""),
    )


def _f_diverging(rs: RecordSet, col: str, val_col: str) -> Finding | None:
    """双向对比：均值有正有负时，用"以零为轴"的条形看方向分歧。

    序数刻度（显著=+3 … 明显下降=-2）常常同时含正负值，
    这时"首末倍数"这类比值判据失效（负数做除数没有意义），
    而"谁被正面评价、谁被负面评价"恰恰是这类数据最该讲的结论。
    """
    agg: dict[str, list[float]] = defaultdict(list)
    for r in rs.rows:
        k = str(r.get(col, "")).strip()
        v = to_num(r.get(val_col, ""))
        if k and k not in _PLACEHOLDER and v is not None:
            agg[k].append(v)
    if len(agg) < 3:
        return None
    means = {k: round(sum(v) / len(v), 2) for k, v in agg.items()}
    pos = [v for v in means.values() if v > 0]
    neg = [v for v in means.values() if v < 0]
    if not pos or not neg or len(means) > 14:
        return None                       # 同向的话交给 contrast，不需要双向轴
    items = sorted(means.items(), key=lambda kv: -kv[1])
    span = max(means.values()) - min(means.values())
    sal = min(1.0, span / 4.0) * _evidence_factor(sum(len(v) for v in agg.values()))
    if sal < 0.2:
        return None
    cats = [k[:16] for k, _ in items]
    vals = [v for _, v in items]
    hi, lo = items[0], items[-1]
    return Finding(
        kind="diverging",
        dim=col,
        title=f"各{col}的{val_col}对比",
        claim=(
            f"按「{col}」看{val_col}出现方向分歧：{hi[0]} 最高（{hi[1]}），{lo[0]} 最低（{lo[1]}），"
            f"正负跨度 {span:.2f}；{len(pos)} 项为正、{len(neg)} 项为负，"
            f"说明文档对这些方面的评价并不一致。"
        ),
        salience=round(sal, 3),
        strength=_strength(sal),
        chart={"type": "bar-diverging", "unit": "", "categories": cats,
               "series": [{"name": val_col, "data": vals}]},
        table={"cols": [col, f"{val_col}均值", "样本数"],
               "rows": [[k, round(v, 2), len(agg[k])] for k, v in items]},
        basis=f"口径：按 {col} 分组对 {val_col} 取均值，零为分界；正值代表正向、负值代表负向",
    )


# ---------------------------------------------------------------- 关键词共现（补充视角）

def _f_cooccurrence(model, keywords: dict) -> Finding | None:
    top = [k["word"] for k in (keywords or {}).get("top") or []][:26]
    if len(top) < 8:
        return None
    vocab = set(top)
    full = "\n".join(t for _c, t in model.chapter_texts())
    pair: Counter = Counter()
    node: Counter = Counter()
    sents = 0
    for _ch, text in model.chapter_texts():
        for sent in split_sentences(text):
            if len(sent) > 300:
                continue
            ws = [w for w in tokenize(sent) if w in vocab]
            uniq = sorted(set(ws))
            if len(uniq) < 2:
                continue
            sents += 1
            for w in uniq:
                node[w] += 1
            for i in range(len(uniq)):
                for j in range(i + 1, len(uniq)):
                    pair[(uniq[i], uniq[j])] += 1
    if sents < 5 or len(pair) < 10:
        return None
    # 滤掉"本来就是一个词被切成两半"的伪词对（如"教育部—直属"）
    def not_fragment(a: str, b: str, c: int) -> bool:
        for joined in (a + b, b + a):
            if full.count(joined) >= 0.7 * c:
                return False
        return True

    links = [{"source": a, "target": b, "value": c}
             for (a, b), c in pair.most_common(45) if c >= 2 and not_fragment(a, b, c)]
    nodes = [{"name": w, "value": c} for w, c in node.most_common(26)]
    if len(links) < 8:
        return None
    top_link = max(links, key=lambda l: l["value"])
    top_pair = ((top_link["source"], top_link["target"]), top_link["value"])
    sal = min(1.0, len(links) / 45) * 0.55 + 0.25
    return Finding(
        kind="cooccurrence",
        dim="关键词共现",
        title="关键词共现网络",
        claim=(
            f"高频词在 {sents} 个句子中共现，形成 {len(nodes)} 个节点、{len(links)} 条边；"
            f"最强关联是「{top_pair[0][0]}—{top_pair[0][1]}」（同现 {top_pair[1]} 次），"
            f"提示这是文档最核心的议题组合。"
        ),
        salience=round(sal, 3),
        strength=_strength(sal),
        chart={"type": "graph", "nodes": nodes, "links": links},
        table={"cols": ["词对", "同现次数"],
               "rows": [[f"{a} — {b}", c] for (a, b), c in pair.most_common(15)]},
        basis="口径：同一句中共同出现即计 1 次，取共现 ≥2 次的词对；边越粗代表议题绑定越紧",
    )


# ---------------------------------------------------------------- 编排

def _entity_col(rs: RecordSet) -> str:
    """找「实体维度」——能回答"谁占多少"的那一列。

    三条判据，都只看结构，不写领域词表：

    ① **有重复**（去重后 < 行数）：逐行唯一的列是「条目名」（一个项目一行），
       按它算占比就是 15 个项目各占 6.7%，等于什么也没说；
    ② **取值短**（中位长度 ≤ 8）：实体名是短名词短语（`郑州大学` 4 字、
       `星辰新能源` 5 字），而条目名往往是长标题（`乡村振兴背景下农村电商…` 10 字）。
       这是"名字"和"标题"的结构差异，换成任何中文表格都成立；
    ③ **不是数值、不是序号**：`经费` 60 行有 47 个不同金额，按它算占比会得到
       「经费构成（按经费）」这种自己对自己的图。

    满足条件的列里取基数最高的那个 —— 越具体的主体，读者越想问"它占多少"。
    一个都没有就退回 `_cat_cols` 的第一列（真正的分组维度）。
    """
    cols = list(getattr(rs, "columns", []) or [])
    rows = list(getattr(rs, "rows", []) or [])
    if not cols or len(rows) < 3:
        return ""
    types = getattr(rs, "types", {}) or {}
    best, best_n = "", 0
    for c in cols:
        if types.get(c) == "numeric":
            continue
        if re.fullmatch(r"(序号|编号|行号|No\.?|id|ID|#)", c.strip()):
            continue
        vals = [str(r.get(c, "")).strip() for r in rows]
        vals = [v for v in vals if v]
        if len(vals) < 3:
            continue
        n = len(set(vals))
        if n < 3 or n >= len(vals):          # ① 逐行唯一 = 条目名
            continue
        med = sorted(len(v) for v in vals)[len(vals) // 2]
        if med > 8:                          # ② 太长的多半是标题，不是主体名
            continue
        if n > best_n:
            best, best_n = c, n
    if best:
        return best
    cats = _cat_cols(rs)
    return cats[0] if cats else ""


# ---------------------------------------------------------------- 事实表为什么不出图
#
# 曾经想给"叙事型文档"加一条事实表保底：它们没有表格，结论全来自句子画像，
# 27 条可计量事实一张图都出不来。写了三道闸门（≥8 条 / 主体可读 / 单位一致）
# 之后实测，**通过闸门的文档，出来的图也是垃圾**：
#
#   一篇科技报道 9 条标"金额"的事实分别是
#     牛油果单价 10 元 / 2025 年产季年产值 15.21 亿 / 每年亩均分红 7000 元
#     每亩成本 -433 元 / 2024 年代餐市场规模 2210 亿 / 2027 年预测 3500 亿
#
# 它们同叫"金额"，但**没有任何可比性**（量级差 11 个数量级，含义完全不同）。
# 排在一张图上，读者只会得出错误结论。
#
# 所以：叙事型文档的"业务含义"不该用统计图承载，它的正确载体是
# **要素卡片**（`analyzers/llm_profile.py` 抽的关键要素）与**事实明细**。
# 报告里会明说这一点（见 `pipeline` 里的同名注释），而不是硬凑一张伪图。


def build_findings(model, recordsets: list[RecordSet], keywords: dict,
                   max_items: int = 7) -> list[Finding]:
    """在全部记录集上试跑所有视角，按显著性择优，去重后限量输出。"""
    pool: list[Finding] = []

    def safe(gen, *a):
        try:
            return gen(*a)
        except Exception:
            return None

    # **文档级路由：名单型文档只用表格通道出图。**
    #
    # 判据不是体裁，是"有没有一份 ≥25 行、带唯一标识列的表格" ——
    # 立项名单、花名册、资产清单、通讯录都长这样。
    #
    # 这类文档的读者要看的是「哪个学科/省/高校有几个」，也就是**文档自带的字段**
    # （序号/项目名称/高校/省份/院校层级/学科门类/项目类别/经费/年份）。
    # 而 `triples` / `text-stance` / `text-units` 是我们从句子和立场**推出来的**
    # 记录集，它们的维度（主体/指标/方面/等级/所在章节）是**分析产物，不是文档字段**。
    # 让它们出图只会得到「指标分布（全 7 类）」「主体分布（前 20 名）」
    # 「关键词共现网络」这类噪声 —— 实测一份 60 条名单出了 13 张图，
    # 其中 4 张是这种，而参考报告 6 张全是文档字段的分布。
    # **名单型：整份文档只有一张大表**（名单 / 花名册 / 资产清单都是这样）。
    #
    # 不能只看"某张表 ≥25 行且有 id 列" —— 财报里"应收账款账龄"这类表
    # 也满足（30 行 + 序号列），会把 186 页财报误判成名单，
    # 图从 13 张砍到 7 张（实测踩过）。**名单的本质是"整份文档就是这一份名册"**，
    # 所以加一条：表格记录集只能有一个。
    _tables = [rs for rs in recordsets if rs.source == "table"]
    roster_rs = None
    try:
        from ..analyzers.roster_insight import select_roster_recordset

        roster_rs = select_roster_recordset(recordsets)
    except Exception:
        roster_rs = None
    # 单表名单仍走原判据。多表时只要合并后的名单占了表格行数的多数，
    # 也按名单处理，避免财报里某一张小表碰巧像名单就把整份文档带偏。
    if roster_rs is not None and len(_tables) == 1 and _is_roster(_tables[0]):
        roster = True
    elif roster_rs is not None:
        table_rows = sum(len(t.rows) for t in _tables) or 1
        roster = len(roster_rs.rows) >= 25 and len(roster_rs.rows) >= table_rows * 0.5
    else:
        roster = len(_tables) == 1 and _is_roster(_tables[0])

    for rs in recordsets:
        if roster and roster_rs is not None and rs is not roster_rs:
            continue
        if roster and rs.source != "table":
            continue
        cats = _cat_cols(rs)
        nums = _num_cols(rs)
        times = _time_cols(rs)
        val_col = _measure_col(rs)
        # 涉及数值的视角必须限定在同一量纲内
        num_rs, unit = _unit_scope(rs) if val_col else (rs, "")

        def adopt(f: Finding | None) -> None:
            if not f:
                return
            f.src = getattr(rs, "source", "") or ""
            if unit:
                f.basis += f"；数值量纲统一为「{unit}」，其余量纲的记录未计入本图"
            # **表格记录集的证据强度要单独标定。**
            # `_evidence_factor` 是 `n/20`，本意是"样本越少越不可信"——
            # 对句子画像（抽样性质）成立，对**表格不成立**：表格的每一行
            # 都是原文里的精确账目，11 行的利润表（营业收入/成本/费用…）
            # 比 480 条句子的章节分布更有信息量。
            # 但按 n/20 算，前者 0.55、后者 1.0，财务图永远挤不进前 10。
            # 这里按 10 行重标定，把比值补偿回来；4 行的表仍然只有 0.4，不会虚高。
            # 10 而不是 12：11 行的利润表在 /12 下系数 0.917，
            # 补偿后 0.697，恰好差 0.017 输给 `关键词共现`（0.714）——
            # 于是"营业收入/成本/费用谁高谁低"这张最该出的图被挤掉了。
            if getattr(rs, "source", "") == "table" and len(rs.rows) < 20:
                old = min(1.0, len(rs.rows) / 20.0)
                new = min(1.0, len(rs.rows) / 10.0)
                if old > 0:
                    f.salience = round(min(1.0, f.salience * new / old), 3)
                    f.strength = _strength(f.salience)
            # 数值若是"编码所得"而非原文数值，必须写进这张图的口径，不能让读者误当实测值
            if getattr(rs, "caveat", ""):
                f.basis += f"；注意：{rs.caveat}"
                f.derived = True
                # 编码刻度的证据强度低于原文字面数值，让 T1/T2 的图优先占据名额
                f.salience = round(f.salience * 0.85, 3)
                f.strength = _strength(f.salience)
            pool.append(f)

        def mark_meta(f: Finding | None) -> None:
            """这张图是不是只用元维度（我们给句子贴的标签）得出的？

            只要用到至少一个内容维度（实体、主体、指标、章节…），它讲的就是文档本身。
            判据是维度名全部落在该记录集的 meta_cols 里——不靠视角、不靠通道名。
            """
            cols = set(getattr(rs, "meta_cols", None) or [])
            if not cols or not f:
                return
            parts = [p.strip() for p in re.split(r"[×/、]", str(f.dim or "")) if p.strip()]
            if parts and all(p in cols for p in parts):
                f.meta = True

        # 分类维度同时试「计数」与「对度量列求和/均值」两种口径。
        # 旧版只传 val_col，后果是：文档里只要存在金额列，所有分类维度都会被画成金额图，
        # 而名单类文档的叙事主体是数量与结构（谁多、分布是否集中），不是钱怎么分。
        # 参照的立项分析报告 6 张图全部是分组计数、0 张金额求和。
        vcols = [None] + ([val_col] if val_col else [])
        # **名单型表格只走计数口径**。参考报告 6 张图全是「哪个学科/省/高校有几个」，
        # 一张金额求和都没有。原因是名单里每行是一个独立个体，
        # "北京有 272 个项目"是事实，"北京有 8500 万元经费"只是把金额加总，
        # 回答不了"北京强不强"——因为项目数才是这个名单的计量单位。
        if roster and rs.source == "table":
            vcols = [None]
        for col in cats:
            for gen in (_f_composition, _f_ranking, _f_pareto):
                for vc in vcols:
                    adopt(safe(gen, num_rs if vc else rs, col, vc))
        # 主体单独走一个视角：它基数太高，进不了上面的常规视角
        subj_f = safe(_f_subject_focus, rs)
        if subj_f:
            pool.append(subj_f)     # 计数口径，不受量纲归一/编码折减影响
        # 趋势：逐个试度量列（求和/计数/均值），同一时间轴最终只留最显著的一条
        real_times = set(_real_time_cols(rs))
        for tcol in times:
            cand_cols = ([val_col] if val_col else []) + [c for c in nums if c != val_col] + [None]
            for vcol in cand_cols:
                adopt(safe(_f_trend, num_rs if vcol else rs, tcol, vcol))
                # 增速只在真正的时期列上算：分桶轴（进度/阶段）没有等间距前提
                if tcol in real_times:
                    adopt(safe(_f_growth, num_rs if vcol else rs, tcol, vcol))
        for i in range(len(cats)):
            for j in range(i + 1, len(cats)):
                adopt(safe(_f_cross, rs, cats[i], cats[j]))
                # 同一对维度两种画法（热力图看异常格 / 堆叠看结构），
                # 谁上由显著性决定——信息有重叠，不两张都出。
                adopt(safe(_f_stacked, rs, cats[i], cats[j]))
                adopt(safe(_f_stacked, rs, cats[j], cats[i]))
        for ncol in nums:
            adopt(safe(_f_distribution, num_rs, ncol))
        # 行标签 × 每个数值列：谁最高、谁最低。
        # 表格类记录集的主要结论来源 —— `项目` 这类列每行唯一，
        # 进不了 _cat_cols（那是给"分组计数"用的），必须单独走一条路。
        #
        # 同一行标签下有多个数值列时（环比/同比/累计），只出一张：
        # 三张几乎一样的条形图是冗余，而"同一维度不重复出图"是既有规则。
        # 选哪一列用**极差**而不是显著性分数 —— 显著性用的是 z（极差/标准差），
        # 衡量的是"相对分化"，会把 11.7 个百分点（环比，sd 小）判得比
        # 29.3 个百分点（同比，sd 大）更值得画，与"哪个指标差得最厉害"的直觉相反。
        for lcol in _label_cols(rs):
            best_f, best_span = None, -1.0
            for ncol in nums:
                f = safe(_f_value_rank, rs, lcol, ncol)
                if not f:
                    continue
                span = _col_span(rs, ncol)
                if span > best_span:
                    best_f, best_span = f, span
            if best_f:
                adopt(best_f)
        for vcol in ([val_col] if val_col else []) + [c for c in nums if c != val_col]:
            for col in cats:
                adopt(safe(_f_contrast, num_rs, col, vcol))
                adopt(safe(_f_diverging, num_rs, col, vcol))
        for f in pool:
            mark_meta(f)

    # **文本统计图全局关闭（2026-10-29）。**
    #
    # 这些图描述的是"这份文档是怎么写的"，不是"文档里的事是什么"：
    #   论述功能构成（陈述句占 62%）、情感分分布、信息密度、
    #   论述功能 × 数据句交叉、方面分布……
    #
    # 用户上传一份立项名单，他想知道"哪个学科最多、哪个学校最多"，
    # 不会问"这份名单的句子有多长"。实测年报 13 张图里 10 张是这类，
    # 新闻 12 张里 11 张是这类 —— 而名单型文档一张都没有。
    #
    # **必须在 pool 阶段删，不能等 picked 之后。**
    # 因为 picked 是按显著性取前 N 个：pool 里有 20 个候选、其中 15 个是噪声，
    # 取前 10 就会捞进 8 个噪声。先删掉，剩下的才是真结论。
    # 删完不足 10 张是正常的 —— 图的数量本来就该由结论数量决定，不该凑数。
    # 一、按**来源通道**删：句子标注和立场标注整类不要。
    _NOISE_SRC = {"text-units", "text-stance", "cooccurrence"}
    pool = [f for f in pool if (getattr(f, "src", "") or "") not in _NOISE_SRC]

    # 二、按**维度名**删：有些维度是抽取时的中间字段，不是文档里的分类。
    #   `主体类型`（公司/产品/项目）是我们给主体打的标签，读者不会问
    #   "这份文档里公司占几成、产品占几成"；
    #   `指标`（营业收入/净利润）是我们从原句里认出来的度量名，
    #   按它算"集中度"等于问"这份文档的指标分得匀不匀"，没有意义。
    #   `情感`/`等级`/`方面` 同理 —— 都是标注，不是事实。
    # 真正有意义的维度只有两类：**主体**（谁）和**时期**（什么时候）。
    _META_DIMS = {
        "主体类型", "指标", "单位", "章节", "主体来源", "原句", "所在章节",
        "实体类型", "情感", "情感分", "事件类别", "论述功能", "主导主题",
        "方面", "方向", "等级", "强度", "程度词", "数据句", "信息密度", "进度",
    }
    def _meta_dim(dim: str) -> bool:
        """维度是不是"抽取时的中间字段"。

        **复合维度要拆开看。** 交叉图（`指标×主体类型`、`实体×情感`）
        的 dim 是拼起来的，单个匹配匹配不上 —— 实测漏掉了 3 张。
        """
        if not dim:
            return False
        parts = re.split(r"[×xX·/]", dim)
        return any(p.strip() in _META_DIMS for p in parts)

    pool = [f for f in pool if not _meta_dim(getattr(f, "dim", "") or "")]

    # 三、按**视角**删：`pareto`（集中度）对"实体"没意义 ——
    # 实体是"谁"，不是可加总的量。问"这份文档里实体分得匀不匀"，
    # 和问"这份名单里人名分得匀不匀"一样，不构成问题。
    pool = [f for f in pool
            if not (f.kind == "pareto" and (getattr(f, "dim", "") or "") == "实体")]

    # 四、关键词共现网络：src 是空串（不是 recordset 产生的），
    # 只能按 kind 删。它描述的是"这些词怎么连在一起"，属于文档本身。
    pool = [f for f in pool if f.kind != "cooccurrence"]

    # **名单型文档保留有业务含义的图类型。**
    # 排名 / 构成 / 交叉热力图 / 有年份时的折线 / 类别堆叠。
    if roster:
        pool = [f for f in pool if f.kind in (
            "ranking", "composition", "cross", "trend", "stacked", "contrast",
        )]

    # 同一(视角, 维度)只留显著性最高的一条
    # **去重 key 用 (视角, 维度)，不用标题。**
    # 原来按标题去重，于是「股东性质构成（按持股比例）」和「股东性质构成」
    # 被当成两张不同的图，同一个维度出了两遍。
    best: dict[tuple[str, str], Finding] = {}
    for f in pool:
        key = (f.kind, getattr(f, "dim", "") or f.title)
        if key not in best or f.salience > best[key].salience:
            best[key] = f
    # 元维度让位：描述"我们怎么给句子贴标签"的结论（论述功能/情感/数据句…）
    # 不该压过"文档讲了什么"的结论。纯文本文档里所有结论都是元维度，
    # 那时全部同为 meta，相对顺序不受影响；一旦文档还有内容层记录集
    # （表格/三元组/实体），元维度整体排到内容层之后。
    ranked = sorted(best.values(), key=lambda f: (f.meta, -f.salience))

    # 同一维度不重复出图；选哪一种由"类别基数"决定，而不是单纯比分数：
    #   类别少 → 构成（环形，读占比）；类别多 → 排名（条形，读次序与差距）
    groups: dict[str, list[Finding]] = defaultdict(list)
    for f in ranked:
        groups[f.dim or f.title].append(f)

    picked: list[Finding] = []
    cross_used = 0
    dual_used = 0
    pareto_used = 0
    stacked_used = 0
    # 分桶后仍按"是否元维度 + 最高显著性"排序，否则上面的让位会被这一层重新抬回去
    for dim, fs in sorted(groups.items(),
                          key=lambda kv: (all(x.meta for x in kv[1]),
                                          -max(x.salience for x in kv[1]))):
        uniq = max((len(x.table.get("rows", [])) for x in fs), default=0)
        # diverging 排在最前：它只在"均值有正有负"时才会产出，
        # 一旦产出就比构成图更能说明问题（谁被正面评价、谁被负面评价）
        # 帕累托排在排名之前：它只在"不到 45% 的类别就贡献一半总量"时才产出，
        # 那种情况下"少数占多数"才是核心信息，纯条形表达不出来；
        # 不集中时帕累托不产出，自然退回排名图。信息严格多于纯条形，不是损失。
        order = (["diverging", "value_rank", "subject", "composition", "pareto", "ranking",
                  "contrast", "distribution", "stacked", "cross", "growth", "trend"]
                 if uniq <= 8 else
                 ["diverging", "value_rank", "subject", "pareto", "ranking", "composition",
                  "contrast", "distribution", "stacked", "cross", "growth", "trend"])
        # **名单型文档让排名优先于帕累托。**
        # 帕累托只讲"前几个占了多少"，而名单读者要看的是"29 个门类各多少、
        # 断层在哪一名"—— 参考报告的图3 就是全 29 类的横向条形，不是帕累托。
        # 帕累托不是错，是信息更少；同一维度只能出一张时，优先给信息多的那张。
        if _is_roster(rs):
            order = [k for k in order if k != "pareto"] + ["pareto"]
        # 同一维度若有更显著的视角，就不再考虑弱视角
        cands = [x for x in fs if x.strength != "弱"] or fs
        fs = cands
        # trend 与 growth 是同一条时间轴的两种画法：trend 看"量的变化"，
        # growth 看"变化率的变化"。
        # 两者不比分数——显著性公式各自标定，跨视角比大小没有意义
        # （趋势只要首尾翻倍就饱和到 1.0，增速再明显也比不过）。
        # 判据改成"信息量"：growth 的图里已经用次轴折线画出了当期值，
        # 也就是它包含了 trend 的全部信息，还多一条增速；所以只要 growth 产出，
        # 就由它代表这条时间轴。增速不分化时 growth 根本不产出，那时自然退回 trend。
        gg = [x for x in fs if x.kind == "growth"]
        if gg:
            keep = max(gg, key=lambda x: x.salience)
            fs = [x for x in fs
                  if x.kind != "trend" and (x.kind != "growth" or x is keep)]
        # 计数口径优先：同维度上「有多少」比「值多少」更先回答。
        # 但优先是有条件的——只在该计数图"没有明显逊于本维度最优解"时才优先：
        # 名单里"每个单位恰好一行"时，按单位计数得到的是 12 个 1，完全均匀、
        # 信息量为零（sal 0.37），若死守无条件优先，它会把同维度显著性 1.00 的
        # 排名图挤掉。参照报告的 6 张图之所以都是计数，是因为它的计数本身有梯度。
        top_sal = max((x.salience for x in fs), default=0.0)
        fs.sort(key=lambda x: (0 if (x.count_based
                                     and x.salience >= top_sal - _COUNT_PRIORITY_SLACK)
                               else 1,
                               order.index(x.kind) if x.kind in order else 99,
                               -x.salience))
        # 限流在"排好序之后"按实际选中的图型计，不能在排序前看 fs[0]——
        # 那样限流是否生效取决于列表顺序的巧合（曾因此一份报告出了 4 张帕累托）。
        # 名额用完时是"这个维度改用次优视角"，不是"整个维度不出图"。
        head = next((x for x in fs
                     if not (x.kind == "cross" and cross_used >= 2)
                     and not (x.kind == "stacked" and stacked_used >= _STACKED_MAX_PER_DOC)
                     and not (x.kind == "pareto" and pareto_used >= _PARETO_MAX_PER_DOC)),
                    None)
        if head is None:
            continue
        if head.kind == "cross":
            # 交叉图信息密度高但可读性重，最多留 2 张，避免挤掉单维度视角
            cross_used += 1
        elif head.kind == "stacked":
            stacked_used += 1
        elif head.kind == "pareto":
            # 帕累托信息密度高于纯条形，但一份报告里 3 张竖柱就会显得单调，
            # 且会挤掉横向条形这类更好读的图型。
            pareto_used += 1
        picked.append(head)
        fs = [head] + [x for x in fs if x is not head]
        # 例外：全文档最多允许一个维度同时保留「计数」与「求和」两张图。
        # 参照报告每个维度只画一张计数图，但金额并非没有价值——给它留一个名额即可，
        # 不能每个维度都出两张，否则会把单维度叙事（院校层级等）挤掉。
        if len(picked) < max_items and dual_used < 1:
            for extra in fs[1:]:
                if extra.count_based != fs[0].count_based and extra.strength != "弱":
                    picked.append(extra)
                    dual_used += 1
                    break
        if len(picked) >= max_items:
            break

    # 与上面保持同一排序口径：元维度结论整体排在内容层之后。
    # （这里若只按显著性排，前面的让位会被整段抹掉。）
    picked.sort(key=lambda f: (f.meta, -f.salience))
    picked = picked[:max_items]

    # **关键词共现网络已停用（2026-10-29）。**
    # 它原来是在 picked 截断**之后**无条件追加的，所以上面的 pool 过滤管不到它。
    # 内容上它是"这些词怎么连在一起"，属于文档本身，不回答"文档里的事是什么"。
    # 函数保留在文件里，将来若做"文本风格分析"可以单独开开关。

    # **表格保底**：文档里有"行标签 + 数值列"的表格时，必须至少出一张它的图。
    #
    # 为什么需要保底：表格记录集每张只有 4–20 行，`_evidence_factor` 天然低，
    # 在"按显著性取前 N 张"的竞争里永远输给 480 行的句子画像
    # （`主体分布`/`实体分布`/`关键词共现`）。结果是：12.5 万字的半年报，
    # 1075 条事实、48 张有数值列的表，报告里却一张财务图都没有 ——
    # 读者看不到"营业收入/营业成本/销售费用谁高谁低"，
    # 而那正是这份文档最该说的一句话。
    #
    # 只换**最后一名**，不覆盖已经选中的内容层结论；表格图本身也要过
    # 显著性门槛（pool 里的都已经过了），不是硬塞一张没有信息的图。
    if picked and not any(f.src == "table" for f in picked):
        tbl = [f for f in pool if f.src == "table" and f not in picked]
        if tbl:
            best_tbl = max(tbl, key=lambda f: f.salience)
            # 只在它比末位"更值得"时才换：显著性不低于末位的 60%。
            # 门槛放这么低是因为两者标定不同（表格按 12 行重标定过），
            # 但也不能让一张 0.2 的图顶掉 0.9 的结论。
            if best_tbl.salience >= picked[-1].salience * 0.6:
                picked[-1] = best_tbl

    # 名单终选保留构成（饼/环）、排名（纵/横柱）、交叉热力图、年份折线与堆叠。
    if roster:
        picked = [f for f in picked if f.kind in (
            "ranking", "composition", "cross", "trend", "stacked", "contrast",
        )]

        # **名单的分布图不该被"梯队不明显"挡掉。**
        # 一份 320 行的教育部名单，32 个省各约 10 个案例 —— 头部/中位 ≈ 1.2，
        # 按默认门槛 1.6 会被判"排不出梯队"直接丢弃，整份名单只剩 2 张图，
        # 而"各省分布"恰恰是读者最想看的第一张。
        # 均匀本身也是结论：实测一份教育部名单 32 个省**各 10 个**（配额制），
        # 结论写成「分布相对均匀：最高 上海市 10 条，最低 西藏自治区 9 条，
        # 前三名合计仅占 9.4%」—— 这句话本身就是读者要的信息。
        # `_tier_claim` 里本来就有"分布相对均匀"这一支，只是闸门先把它拦掉了。
        covered = {f.dim for f in picked if f.kind == "ranking"}
        for rs in [r for r in recordsets if getattr(r, "source", "") == "table"]:
            for c in _cat_cols(rs)[:4]:
                if c in covered or len(picked) >= max_items:
                    continue
                f = _f_ranking(rs, c, None, min_ratio=0.9, min_sal=0.0)
                if f:
                    picked.append(f)
                    covered.add(c)

        if not any(f.kind == "trend" for f in picked):
            for rs in [r for r in recordsets if getattr(r, "source", "") == "table"]:
                for tcol in _real_time_cols(rs):
                    if len(picked) >= max_items:
                        break
                    f = _f_trend(rs, tcol, None)
                    if f:
                        picked.append(f)
                        break
        if not any(f.kind == "cross" for f in picked):
            crosses = [f for f in pool if f.kind == "cross"]
            if crosses:
                best_c = max(crosses, key=lambda x: x.salience)
                if len(picked) < max_items:
                    picked.append(best_c)
                else:
                    picked.sort(key=lambda x: (x.meta, -x.salience))
                    picked[-1] = best_c

    # **「排行」旁边应该有「占比」。**
    #
    # 已经按某个维度排了值（"各高校的经费排行"），读者紧接着就会问
    # "那它占多少"。两者是同一份数据、同一个维度，成本为零。
    #
    # 但原来经常只有排行没有占比，原因有两个：
    #   ① 名单型文档只走计数口径（对齐参考报告的"北京 272 项"），金额维度根本不进图；
    #   ② 「承担单位」这类列基数太高（12/15），被判成行标签，只进排行不进构成。
    # 于是"某所高校占资助总额多少"这个问题，一张图都回答不了。
    # **只对"整份文档就是一张表"的文档补**（名单 / CSV / 单个 Excel 表）。
    # 财报那种 74 张表的文档，各表本来就有自己的构成图，再从别的表里挑一张
    # 塞进来只会挤掉更该保留的结论（实测把「各关联方构成」挤掉了）。
    tables = [rs for rs in recordsets if getattr(rs, "source", "") == "table"]
    if len(tables) == 1:
        rs = tables[0]
        nums = _num_cols(rs)
        col = _entity_col(rs) if nums else ""
        if col and not any(f.kind == "composition" and not f.count_based
                           and f.dim == col for f in picked):
            f = _f_composition(rs, col, nums[0])
            if f:
                if len(picked) < max_items:
                    picked.append(f)     # 有空位就加，不挤掉已有结论
                elif f.salience >= picked[-1].salience * 0.5:
                    picked[-1] = f

    if roster:
        # 后补进来的分布图要重新排序，否则它们会排在最后
        picked.sort(key=lambda f: (f.meta, -f.salience))

    return picked


_PREVIEW_ROWS = 60          # 明细表带进报告的行数上限
_PREVIEW_CELL = 160         # 单元格截断长度（原句可能很长）


def _preview_row(rs: RecordSet, row: dict) -> dict:
    out = {}
    for c in rs.columns:
        v = row.get(c, "")
        if isinstance(v, float):
            v = round(v, 6)
        elif v is not None and not isinstance(v, (int, str)):
            v = str(v)
        if isinstance(v, str) and len(v) > _PREVIEW_CELL:
            v = v[:_PREVIEW_CELL] + "…"
        out[c] = v
    return out


def build_chart_plan(model, recordsets: list[RecordSet], keywords: dict,
                     max_items: int = 10) -> dict:
    """产出报告可直接消费的图表计划。

    默认 10 张（原 7 张）。改的理由是财报这类文档：7 张的配额下，
    财务表的排行图只能挤进 1 张，其余全是"主体类型构成""关键词共现"
    这类文本层图 —— 读者看不到"营业收入/营业成本/销售费用谁高谁低"，
    而那才是这份文档最该说的东西。
    每张图仍要过显著性门槛（0.15），不是硬塞。
    """
    findings = build_findings(model, recordsets, keywords, max_items)
    return {
        "available": bool(findings),
        "count": len(findings),
        "recordsets": [
            {"name": rs.name, "source": rs.source, "rows": len(rs.rows),
             "columns": rs.columns, "types": rs.types, "note": rs.note,
             "warn": rs.warn,
             # 明细表用：只把前若干行带进报告，长文档不至于把 HTML 撑爆
             "preview": [_preview_row(rs, r) for r in rs.rows[:_PREVIEW_ROWS]]}
            for rs in recordsets
        ],
        "findings": [
            {
                "kind": f.kind, "title": f.title, "claim": f.claim, "dim": f.dim,
                "salience": f.salience, "strength": f.strength, "derived": f.derived,
                "chart": f.chart, "table": f.table, "basis": f.basis,
                "count_based": f.count_based,
                # 来源通道（table / triples / text-units / text-stance…）。
                # 报告里不用它渲染，但排查"这张图到底来自哪"时必须看得到。
                "src": f.src,
            }
            for f in findings
        ],
    }

from .roster_charts import apply_wanted_chart_types, enrich_roster_chart_plan  # noqa: E402
