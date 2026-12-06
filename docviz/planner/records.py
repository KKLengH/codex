"""L1 事实层：把非结构化正文转成"可分组计数"的记录集。

这一步是整条推导链的地基 —— 结构化数据不是用户导入的，
而是系统从文档内容里自己挖出来的。三条通道，按可信度降序：

  A. 显式表格   docx / md / pdf 中的表格 → 表头即维度，每行即记录
  B. 条目化清单 编号项 / 项目符号项，每行能解出"主体 + 数值"
  C. 叙述句三元组 (主体, 指标, 数值)，对纯叙述型文档同样有效

产出统一的 RecordSet：列 = 维度，行 = 记录。后续所有分析视角
（构成 / 排名 / 趋势 / 交叉 / 分布）都只是对 RecordSet 的切片聚合。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING

from ..models import DocumentModel

if TYPE_CHECKING:
    from ..config import Config
from ..nlp.direction import change_metric, sign_at, sign_of, sign_of_label
from ..nlp.segment import split_sentences
from ..nlp.tokenizer import posseg_cut
from ..nlp.units import (CN_NUM_RE, DUR_RE, NUM_RE, UNIT_METRIC, UNIT_PATTERN,
                         cn_parse, dur_parse, parse_num)
from .vlayout import is_bare_number

_SAMPLE_CHARS = 300_000
_MAX_TRIPLES = 5000

# 数值 + 量词：量词决定这条事实的指标口径
_NUM_RE = NUM_RE
# 中文数字 + 量词（`十五个工作日` / `三年` / `三十日`）。
# 公文、法规、合同里期限几乎都写中文数字，只认阿拉伯数字等于整类抽不出来。
_CN_NUM_RE = CN_NUM_RE
# 期限通道（阿拉伯数字 + 年/日/天/周）。这三个单位不进单位表（会和纪年、日期
# 撞车），所以必须靠上下文判据放行 —— 见 units.dur_parse。
_DUR_RE = DUR_RE
_UNIT_METRIC = UNIT_METRIC
# 指标提示词：决定这条数值"在量什么"。
# **不含方向词**：增长/下降/提升 不是"在量什么"，是"往哪变"。
# 早期版本把它们放在这里，于是 `下降1.8%` 得到 指标="下降"、数值=+1.8 ——
# 方向被写进列名，符号丢了，和 gold 的 -1.8 永远对不上；
# 而且"涨"和"跌"被拆成两个指标列，均值也就没法算了。
# 方向现在由 `nlp.direction` 折算成符号，指标口径改叫「涨跌幅」/「变动量」。
_METRIC_HINT = [
    "立项", "获批", "入选", "获评", "获得", "资助", "授予", "通过", "受理", "申请",
    "发布", "占比", "比例", "数量", "总数", "经费", "投入",
    "产出", "论文", "专利", "获奖", "招生", "毕业", "就业", "营收", "投资", "出口",
]
# 这些字不能出现在"主体"里（逐字匹配）
_SUBJECT_STOP = set(
    "其中共计总计合计共有达到超过约有约为分别为新增同比环比上年去年今年全年本期"
    "占比完成实现累计平均约占接近不足多达高达约达达至增至降至增幅降幅增长下降"
    "一二三四五六七八九十以上以下多项各类各个全部部分主要其中"
    "扩大加快提高降低减少上升回落攀升回升提升减小"
)
# 这些**词**不能当主体。
# 坑：set("增长下降") 会被拆成单字集合 {'增','长','降','低'}，
# 于是所有双字停用词其实**从未生效过**——写成字符集合等于没写。
# 所以多字词必须单独成表，按整词匹配。
_SUBJECT_STOP_WORDS = set(
    "其中 共计 总计 合计 共有 达到 超过 约有 约为 分别为 新增 同比 环比 上年 去年 "
    "今年 全年 本期 占比 完成 实现 累计 平均 约占 接近 不足 多达 高达 约达 达至 "
    "增至 降至 增幅 降幅 增长 下降 扩大 加快 提高 降低 减少 上升 回落 攀升 回升 "
    "提升 减小 比重 均价 峰值 谷值".split()
)
# 主体应当以名词结尾。若候选**以这些动词收尾**，说明它截到的是谓语而非主语
# （"略回落""分别下降""前三季度平均下降"），这类片段不是主体。
_SUBJECT_TAIL_VERB = set(
    "增长 下降 提升 提高 加快 扩大 回落 上升 减少 降低 攀升 回升 减小 转变 改善 "
    "改善 好转 恶化 波动 持平".split()
) | {
    # 「谓词 + 补语」：`23 起减少到 14 起` 里，量词后跟的是「减少到」而不是名词。
    # 只收这一组固定搭配 —— 不能按"以到/为/达收尾"一刀切：
    # `行为`、`雷达`、`冬至` 都是合法名词。
    "减少到", "增加到", "上升到", "下降到", "提高到", "降低到",
    "回落至", "升至", "降至", "增至", "涨至", "跌至",
    "扩大至", "缩小至", "缩短至", "延长至",
    "涨到", "掉到", "扩张到", "留下", "只剩", "仅剩",
}
# 带宾语的谓词：`公司实现营业收入48.6亿元` 里数值修饰的是**宾语**（营业收入），
# 前面的"公司实现"是外层的主语+谓语。这类动词是汉语里固定的及物谓词，
# 数量有限、与领域无关。取最右一个出现位置切分；切开后不足 2 字就放弃
# （`工业增加值` 会在"增加"处切开只剩"值"，长度检查会退回原文）。
_VERB_OBJ = (
    "实现", "达到", "完成", "超过", "突破", "投入", "支出", "录得", "取得", "贡献",
    "产生", "新增", "增长", "下降", "提高", "降低", "减少", "增加", "上升", "回落",
    "累计", "共计", "合计", "拥有", "覆盖", "服务", "销售", "生产", "进口", "出口",
)
# 名词后缀字：切出来的尾巴以它们开头，说明刚才切在名词内部（`覆盖率` → 率仅）。
_NOMINAL_SUFFIX = set("率量额值数度比性者费期件项种额")
# 副词头：`增长最为迅猛` 切出"最为迅猛"，那是谓语短语不是名词。
_ADVERB_HEAD = set("最较更均都也还仅约近超已正将很极")
# 「从 X 增/涨/降/减 到 Y」——Y 的主体在「从」之前。
# `研发人员数量从 2023 年的 1240 人增加到 1560 人` 里，1560 的主体是「研发人员数量」，
# 而左窗口只能看到「1240人增加」。判据是语法骨架（从/由 + 数量 + 变动谓词），
# 不依赖任何领域词表。
# 型号：字母 + 数字（`清音M2`、`悦听Pro7`、`A3`）。用来判断"哪个主体更有区分性"。
_MODEL_NO = re.compile(r"[A-Za-z]+\s*\d+")


def _should_route_llm(chars: int, n_facts: int, n_numbers: int) -> bool:
    """规则覆盖度过低 → 这份文档多半是规则不熟的版式，把整份交给模型。

    判据是**自诊断**，不是体裁白名单（白名单会退化成"已知体裁"的牢笼）：
      * 文档够长（≥1500 字）才值得切；
      * 数字够多（≥ 1 个 / 300 字）才说明"有东西可抽"，
        纯叙述散文切了也白花钱；
      * 规则每千字抽到的事实 < 2 条 —— 说明这个版式规则没认出来。
    """
    if chars < 1500 or n_numbers < chars / 300:
        return False
    return n_facts / max(1.0, chars / 1000.0) < 2.0
_FROM_CHANGE = re.compile(
    r"[从由][^，。；：]*?(?:增加|增长|上涨|上升|提升|提高|升至|增至|涨至|"
    r"下降|减少|降低|回落|缩短|延长|扩大|缩小|降至|减至|跌至|达到|至|到)")
# 出现这些词性就不是光杆名词短语：数词 m / 代词 r / 介词 p / 连词 c /
# 助词 u / 副词 d / 方位词 f（`规模以上`）。
_NON_NOUN_FLAGS = {"m", "r", "p", "c", "u", "d", "f"}
# 旧的"边界字切分"法在此正式退役：单字（增/减/总/同/比/上/全…）既会成词
# （增加值 / 总额 / 全国 / 同比上涨），又会被当成连接字切碎主语，单字表无法两全。
# 现在改走 `_pick_subject` 里的「最右名词段 + 尾部谓词剥离 + 左侧连接词前缀」
# 三段式，不再依赖这张表。保留空集合只为不破坏任何潜在引用。
_BOUNDARY = set()

# 尾部"谓词 / 时间 / 速率 / 比较"残尾：位于「主语 + 这些 + 数值」结构里数值左侧、
# 主语右侧，本身不是主语。剥掉它们，真正的主语才露出来。反复剥（最长匹配优先）。
#   · 时间比较标记：同比 / 环比 / 同 / 比 / 环（含被 16 字窗口截断的单字）
#   · 速率度量名词：涨幅 / 降幅 / 增速 …（"全国居民消费价格同比涨幅"的主体是前者）
#   · 谓词动词：上涨 / 下降 / 增长 … 低于 / 高于 / 拉动 / 影响 / 平均 …
#   · 系词 / 约量：为 / 达 / 约 / 在 / 涨 / 跌 …（"涨幅在 X% 左右"里的"在"）
_TAIL = re.compile(
    r"(同比|环比|同|比|环|"
    r"涨幅|降幅|涨跌幅|跌幅|增速|降速|增长率|下降率|"
    r"上涨|下降|增长|提升|提高|加快|扩大|回落|上升|减少|降低|攀升|回升|减小|"
    r"转变|改善|好转|恶化|波动|持平|变动|收窄|上扬|下行|下滑|走高|走低|企稳|"
    r"转正|转负|增收|减收|提速|放缓|走阔|上行|"
    r"低于|高于|拉动|上拉|下拉|影响|平均|均|保持|维持|"
    r"为|是|达|达至|共|约|近|超过|超|仅|只|已|仍|尚|突破|在|涨|跌|至|到|"
    r"比上年|较上年|同期|当月|分别|"
    # 情态与业绩变化动词。财报、业绩预告里极高频：
    #   `预计将减少18,444.61万元` → 不剥的话主体是「预计将」
    #   `同比减亏24.53%`           → 不剥的话回指链会一路错到「同向减亏」
    # 都是**封闭类**（情态词 + 涨跌方向词），与领域词表无关。
    r"预计|预计将|将|减亏|增亏|扭亏|预增|预减|预盈|预亏)$"
)
# 比较残尾："涨幅比上半年扩大" 这类，数值在"扩大"之后、窗口之外，整段剥掉。
#
# 「较」与「比」是同一个句式（`较期初增加9.59%` / `较上年同期增加67.01%`），
# 早先只写了「比」，于是财报里所有「较 X 增/减 Y%」的主体都抽成「初增加」——
# 左窗口只剩 `较期` 两个字，`_TAIL` 剥不掉「期」。
# 剥掉之后窗口变空，`_pick_subject` 返回空，才会走"增速回指上一分句"，
# 拿到真正的「总资产」。**这是"垃圾主体挡住房真回指"的典型**：
# 回指只在 `not subj` 时触发，先抽出一个非空垃圾就再也回不去了。
_CMP_TAIL = re.compile(r"(?<![相对类])[比较][一-龥0-9\-—、，。%]{0,16}$")
# 左侧谓词前缀："低于全国城镇整体水平 X 个百分点" 里的"低于"是谓语不是主语
_LEAD_PRED = re.compile(r"^(低于|高于|拉动|上拉|下拉|影响|合计)")
# 左侧"多字虚词"前缀：**闭类**语篇连接词（有限、通用、可穷举），
# 与"领域名词"（开放、不可枚举）有本质区别——这里只处理前者，绝不罗列业务词。
# 例："其中猪肉价格" 会被 `_strip_preamble` 只剥掉"其"、留下"中猪肉价格"；
# 先把整个"其中"剥掉，才露出"猪肉价格"。
_PREAMBLE_WORDS = re.compile(r"^(其中|此外|另有|同时|另外|截至|目前|总体)")
# 仅作"前置连接词"的字符：几乎只做连接/修饰，不会作为名词复合词首字成词。
# 严格排除会成词的字：全 / 增 / 减 / 总 / 同 / 比 / 环 / 上 / 国 / 中 / 业 / 规 /
# 模 / 价 / 格 / 产 / 能 / 居 / 民 / 消 / 费 / 城 / 乡 / 农 / 村 / 服 / 务 / 工 …
# 注意：经 / 日 / 有 必须排除在剥离集之外——它们是合法主语首字
#（经济 / 日本 / 有色金属 / 有限公司），剥掉会把"经济"切成"济"、"日本"切成"本"、
# "有色金属"切成"色金属"，正是此前长主语偶丢首字的根因。
# 注意：**不收「年」**。它既是时间前缀（"2024 年…"），也是大量名词的首字
# （年龄 / 年度 / 年级）。放进来会把 `年龄集中在…` 剥成 `龄集中在…`。
# 年份前缀由 `_LEAD_TIME`（`[去今上本]?[一二三四五六七八九十]?年`）负责。
_PREAMBLE = set(
    "本度今去当该此其各每共收到达为占是在从对与和及的了将把被使由向给较"
    "约超接按据以已让另并至而则且或但也都将才又再很更最不无"
    # 上面这行原来还有 **所 / 会 / 应 / 需 / 能 / 可** 六个字，本轮移出。
    # 它们**同时是常用名词的首字**，剥掉会把词切残：
    #   `所有者权益` → 「有者权益」（业绩快报实测）
    #   `应收账款`   → 「收账款」
    #   `能源消费`   → 「源消费」
    #   `可再生能源` → 「再生能源」
    #   `需求`       → 「求」
    # 这是本项目第 5 次栽在同一个坑上（地→方、年→龄、一→般、月→活、所→有）。
    # 规律：**剥离集里的每一个字，都要问一句"它是不是某个常用词的首字"**。
    # 「一」不进剥离集：它既是序号，也是「一般/一批/一致/一些/一方」的首字。
    # 序号由 `_LEAD_TIME`（一季度）与列表标记 `_LIST_ITEM` 负责。
    # 「月」同理：它是时间前缀，也是「月活/月份」这类名词的首字。
    "等之于二三四五六七八九十第季号期"
)
# 左侧时间 / 数字前缀："前三季度平均…" "2月份PPI…" 这类，主语在它后面
_LEAD_TIME = re.compile(
    r"^(前?[一二三四五六七八九十]+季度|"
    r"[去今上本][一二三四五六七八九十]?年|"
    r"[0-9]+[-—][0-9]+月(份)?|[0-9]+月(份)?|[0-9]+日)"
)
_LIST_ITEM = re.compile(r"^\s*(?:[-*•·]|\d{1,3}[.)、]|[（(]\d{1,3}[）)])\s*(.+)$")
_YEAR_RE = re.compile(r"(19|20)\d{2}")
_YEAR_FULL = re.compile(r"\b((?:19|20)\d{2})\s*年")
_MONTH_RE = re.compile(r"((?:19|20)\d{2})[-/年](\d{1,2})")


def _period_of(sent: str) -> str:
    """从句子推时期：优先 YYYY-MM，退到 YYYY，都没有就空串。"""
    ym = _MONTH_RE.search(sent)
    if ym:
        return f"{ym.group(1)}-{int(ym.group(2)):02d}"
    y = _YEAR_FULL.search(sent)
    return y.group(1) if y else ""
_CJK = r"\u4e00-\u9fa5"
_SUBJECT_TAIL = re.compile(rf"([{_CJK}A-Za-z0-9]{{2,12}})\s*[的，,、：:（(]?\s*$")
_FOOTNOTE_RE = re.compile(r"[\[［]\s*\d{1,2}\s*[\]］]")


@dataclass
class RecordSet:
    """一个有列有行的记录集，是所有分析视角的切片对象。"""

    name: str
    source: str                      # table | triples | list
    columns: list[str] = field(default_factory=list)
    rows: list[dict] = field(default_factory=list)
    types: dict[str, str] = field(default_factory=dict)   # category|numeric|time|id
    note: str = ""
    # 结构自检告警：解析/还原过程中发现"这张表可能不可信"时写在这里，
    # 由报告在记录集卡片和事实明细表头上显式标出来。
    # 起因是一次静默错误：Markdown 表格的空单元格被过滤 → 整行左移一格 →
    # 每个数都挂着错的列名，而 42 行记录全在、13 张图全画、忠实性 1.00，
    # 报告从外表看不出任何异常。**结构问题必须让它自己喊出来**，
    # 不能指望"分数掉了才发现"。
    warn: str = ""
    # 口径警示：数值是"编码所得"而非"原文数值"时，必须写进每张图的口径说明
    caveat: str = ""
    tier: str = "T1"   # 证据等级：T1 字面数值 / T2 可计数 / T3 序数编码 / T4 模糊量词区间
    # 不作为分组维度的列：与数值列是"定义关系"的列，拿它分组只是在复述编码规则
    group_exclude: list = field(default_factory=list)
    # 元维度列：描述的是"我们怎么给句子贴标签"，而不是"文档讲了什么"。
    # 纯文本文档里这些列是唯一可用的维度（那没问题），但只要同一份文档还有
    # 内容层的记录集（表格/三元组），这些列的结论就不该压过内容层的结论。
    meta_cols: list = field(default_factory=list)


# ---------------------------------------------------------------- 工具

def to_num(text: str) -> float | None:
    """把单元格文本转成数值；带 % 的按百分点数值返回。"""
    if text is None:
        return None
    s = str(text).strip().replace(",", "").replace("，", "")
    s = s.replace("％", "%")
    pct = s.endswith("%")
    s = s.rstrip("%").replace(" ", "")
    if not s:
        return None
    try:
        v = float(s)
    except ValueError:
        m = re.search(r"-?\d+(?:\.\d+)?", s)
        if not m:
            return None
        v = float(m.group(0))
    return v


_PURE_NUM = re.compile(r"^[+-]?\d+(?:\.\d+)?%?$")


def looks_numeric(text) -> bool:
    """严格数值判定：只有"纯数字 / 百分比"才算数值列。

    to_num 是宽容的（"0-10%" 也能解出 0），用来取值可以，
    但用来判断"这一列是不是度量"就会把分桶标签、区间名误判成数值。

    **但 PDF 表格里"看起来不纯"的数字必须救回来**：PyMuPDF 按文本块提取，
    千分位逗号常被拆成空格 —— 财报里 `2,180,537,149` 会变成
    `2 180 537 149`、`-10,530,483` 变成 `-10 ,530 ,483`。
    原判据只去逗号、不去空格，于是整张财务表被判成"非数值"，
    数值视角（排名/趋势/分布）一个都不触发 —— 12.5 万字的半年报
    只产出 130 条事实，主体原因就在这里。

    救的判据必须**只认千分位规律**：分隔符后面恰好三位数字才算分隔符。
    `2 180` 不会被粘成 2180（`180` 后面不是数字）；`0 80%` 也不会
    （`80` 只有两位）—— 后者是小数点被拆到上一行的坏值，判成非数值才对。
    """
    if text is None:                      # 注意 0.0 也是假值，不能写成 `text or ""`
        return False
    s = str(text).strip().replace("，", ",").replace("％", "%")
    # 空格千分位：`2 180 537 149` → `2180537149`
    s = re.sub(r"(?<=\d)\s+(?=\d{3}(?:\D|$))", "", s)
    # 逗号/小数点两侧的空格：`-10 ,530 ,483` → `-10,530,483`
    s = re.sub(r"(?<=\d)\s*([,.])\s*", r"\1", s)
    s = s.replace(",", "")
    return bool(_PURE_NUM.match(s))


_CJK_GAP = re.compile(r"(?<=[\u4e00-\u9fa5])[ \t]+(?=[\u4e00-\u9fa5])")


def _clean_cell(text: str) -> str:
    s = re.sub(r"[*`#]+", "", str(text or "")).strip()
    s = re.sub(r"\s+", " ", s)
    # **删掉汉字之间的空格。** PDF 表格里列宽不够时会强制换行，
    # 抽出来就成了 `区域国别学和国际 问题研究`、`信息资源管理与文 献学` ——
    # 这两个会被当成两个不同的学科，图上的标签也会断在词中间。
    # 只删"汉字 + 空格 + 汉字"，中英混排（`A 股`、`GDP 增速`）不动。
    s = _CJK_GAP.sub("", s)
    return s


_HEADER_NUM = re.compile(
    r"^(?:19|20)\d{2}(?:年|年度)?$"      # 2025 / 2025年
    r"|^\d{1,2}\s*月$"                   # 3月
    r"|^\d{4}[-/]\d{1,2}$"               # 2025-03
    r"|^[Qq][1-4]$"                      # Q1
    r"|^第[一二三四五六七八九十百\d]+(?:季度|批|期|项)?$"   # 第三季度 / 第2批
    r"|^[①②③④⑤⑥⑦⑧⑨⑩]$"
)


def _looks_header(row: list[str]) -> bool:
    if len(row) < 2:
        return False
    nonempty = [c for c in row if c]
    if len(nonempty) < 2:
        return False
    # 用严格判定而不是 to_num：to_num 是宽容的，`1—9月同比涨跌幅(%)`
    # 会被它抠出开头的 1.0，于是整张表的表头被当成数据行，列名退化成
    # 「列1/列2/列3」—— 这正是"列2分布"这类伪结论的来源。
    if not all(len(c) <= 16 for c in nonempty):
        return False
    # 整行都是数值 → 这是数据行，不是表头
    if all(looks_numeric(c) for c in nonempty):
        return False
    # 混合行：允许出现"像标签的数值"——年份 / 月份 / 季度 / 序号。
    # 早期一律要求"非数值"，于是 `城市 | 2025 | 2026 | 备注` 这种**以年份为表头**
    # 的宽表（统计公报、预算表、财报最常见）整张表头被判成数据行，
    # 列名退化成「列1/列2/列3/列4」—— 所有结论都变成"列2 的分布"。
    # 判据仍不写领域词表：年份/月份/季度/期次是**中文表格的通用表头形态**。
    for c in nonempty:
        # **数字碎片不是表头词**：PDF 表格里 `.00`、`—`、`%` 这类残留会被
        # `looks_numeric` 判成"非数值"（它确实不是数），于是整行被当表头，
        # 列名变成 `.00`，图标题就成了「各锁的.00排行」。
        # 判据是"去掉标点后还剩不剩实义字符"。
        if not re.search(r"[\u4e00-\u9fa5A-Za-z0-9]", c):
            return False
        if re.fullmatch(r"[.,%％·\-—–_]+", c) or re.fullmatch(r"\.\d+", c):
            return False
        if looks_numeric(c) and not _HEADER_NUM.match(c.strip()):
            return False
    return True


def _norm_value(v: str) -> str:
    s = _clean_cell(v)
    s = s.replace("（", "(").replace("）", ")")
    return s


def _norm_place(v: str) -> str:
    """地名归一：浙江省/浙江/浙江省份 → 浙江。"""
    s = _norm_value(v)
    for suf in ("维吾尔自治区", "壮族自治区", "回族自治区", "特别行政区", "自治区", "省", "市"):
        if s.endswith(suf) and len(s) > len(suf):
            s = s[: -len(suf)]
            break
    return s or _norm_value(v)


# ---------------------------------------------------------------- 通道 A：表格

def _vertical_blocks(model: DocumentModel) -> list:
    """竖排碎片段落还原出的表格，按内容指纹去重。

    文档内部整段重复（网页抓取时正文出现两遍）会还原出两张一模一样的表，
    不去重的话同一批事实被计两遍，所有"占比/集中度"都会偏。
    指纹取 caption + 全部单元格，重复率高的文档也能正确折叠。
    """
    cached = getattr(model, "_vertical_blocks", None)
    if cached is not None:
        return cached
    try:
        from .vlayout import recover_vertical_tables
        blocks = recover_vertical_tables(model)
    except Exception:
        blocks = []
    seen: set[tuple] = set()
    uniq = []
    for tb in blocks:
        fp = (tb.caption, tuple(tuple(r) for r in tb.rows))
        if fp in seen:
            continue
        seen.add(fp)
        uniq.append(tb)
    try:
        model._vertical_blocks = uniq          # 单次分析内复用，别算两遍
    except Exception:
        pass
    return uniq


def _merge_table_continuations(blocks: list) -> list:
    """跨页续表合并：同一张表被切到两页时，第二页没有表头。

    为什么必须做：186 页半年报里 74 张表，**23 张表头判失败**，其中一大半
    就是跨页续表 —— 第二页的第 0 行直接是数据，`_looks_header` 判 False，
    列名退化成 `列1/列2`，整张表在数值视角里作废。

    判据（全部满足才合并，宁可少合不可错合）：

      ① 页号相邻（`page` 只有 PDF 才有，`-1` 表示非 PDF，不参与）；
      ② 列数相同；
      ③ 前表第 0 行像表头；
      ④ 二者满足其一：
         **(a) 后表第 0 行不像表头** —— 第二页直接从数据开始（普通续表）；
         **(b) 后表表头与前表表头逐字相同** —— 每页都重复表头的那种
              （政府/基金委的立项名单、统计附表全是这个形态）。

    **(b) 是本轮补的，而且是主流形态。** 国家社科基金立项名单 99 页，
    每页都印一遍 `序号/涉及学科/课题名称/申请人/责任单位/批准号`，
    原来的判据只认 (a)，于是 99 页被切成 99 张独立小表 ——
    "各高校立项数"只能在每页内部统计，跨页的全校合计永远算不出来。
    表头逐字相同 + 页号相邻，只可能是同一张表，合并是安全的。

    合并后保留前表的表头，`merged_from` 记下由几张拼成，报告里可以说明。
    """
    def _same_header(a: list, b: list) -> bool:
        """两行表头是否逐字相同（去掉空白差异）。"""
        return ([str(x).strip() for x in a] == [str(x).strip() for x in b]
                and any(str(x).strip() for x in a))

    out: list = []
    # **必须单独记"这一块最后合并到第几页"。**
    # 合并后 `prev.page` 仍指向第一页，于是 1+2 合成一块后，第 3 页来比时
    # `3 - 1 = 2 > 1`，判成"不相邻"，合并到此为止 ——
    # 实测 99 页的立项名单只合成了 50 块、每块 56 行，正是这个原因。
    tail_page: list[int] = []
    for tb in blocks:
        prev = out[-1] if out else None
        prev_page = tail_page[-1] if tail_page else -1
        if (
            prev is not None
            and tb.page >= 0 and prev_page >= 0
            and tb.page - prev_page <= 1
            and tb.rows and prev.rows
            and len(tb.rows[0]) == len(prev.rows[0])
            and _looks_header(prev.rows[0])
        ):
            if _same_header(prev.rows[0], tb.rows[0]):
                # 每页重复表头：续上数据行，丢掉这一页重复的表头
                prev.rows.extend(tb.rows[1:])
                prev.merged_from = (prev.merged_from or 1) + 1
                tail_page[-1] = tb.page
                continue
            if not _looks_header(tb.rows[0]):
                first = str(tb.rows[0][0] or "").strip()
                if first and not re.fullmatch(r"(项目|名称|类别|科目|序号|项\s*目)", first):
                    prev.rows.extend(tb.rows)
                    prev.merged_from = (prev.merged_from or 1) + 1
                    tail_page[-1] = tb.page
                    continue
        out.append(tb)
        tail_page.append(tb.page)
    return out


_CODE_TAIL = re.compile(r"^(.*?)([0-9]{2}[A-Z]{2,4}[0-9]{3,5})$")


def _repair_trailing_code(recs: list[dict], header: list[str]) -> list[dict]:
    """把"粘在别的列尾巴上的编号"拆回去。

    PDF 表格里最典型的一种错位：编号列（`批准号`/`项目编号`/`证书编号`）
    在版面上被挤到了上一列的末尾，抽出来就成了
    `中共辽宁省委党校25BKS001`，而这一行的 `批准号` 是空的。

    **不能要求"整列为空"** —— 实测 2750 行里只有 168 行发生了这种挤压，
    批准号列大部分是有值的，整列为空的判据根本不会触发。

    改为按**列的取值形态**认编号列：
      ① 某列的非空值里 ≥80% 是「2 位数字 + 2~4 位大写字母 + 3~5 位数字」；
      ② 该行这一列是空的；
      ③ 另一列的取值以同样的编号形态结尾，且拆完剩下的部分 ≥2 字。
    三条同时成立才动 —— 宁可少修，不可错改。
    """
    if not recs:
        return recs
    code_col = ""
    for c in header:
        vals = [str(r.get(c, "")).strip() for r in recs]
        vals = [v for v in vals if v]
        if len(vals) < len(recs) * 0.2:
            continue
        if sum(1 for v in vals if _CODE_TAIL.match(v)) >= len(vals) * 0.8:
            code_col = c
            break
    if not code_col:
        return recs

    for r in recs:
        if str(r.get(code_col, "")).strip():
            continue
        for c in header:
            if c == code_col:
                continue
            m = _CODE_TAIL.match(str(r.get(c, "")).strip())
            if not m:
                continue
            head, code = m.group(1).strip(), m.group(2)
            if len(head) < 2:          # 拆完只剩一两个字，说明拆错了
                continue
            r[c] = head
            r[code_col] = code
            break
    return recs


def _repair_shifted_column(recs: list[dict], header: list[str]) -> list[dict]:
    """修复"整列空了、内容被挤到右边一列"的错位。

    实测国家社科基金立项名单第 78 页起：`涉及学科` 整列为空，而学科名
    `体育学与健康管理` 被拼到了 `课题名称` 的开头 —— 121 条记录因此
    从学科统计里整体消失（2750 条只剩 2629 条参与统计，而且没有任何提示）。

    判据只看结构，不认学科名：
      ① 某列有 ≥10 个空值（且不是整列都空 —— 整列空说明这列本来就没有）；
      ② 这些空值行在**右边一列**的取值，有一个 ≥3 字的**公共前缀**；
      ③ 这个前缀**不出现在**该列非空行的开头（否则它只是标题的常见开头，
         比如所有课题都以"习近平"开头，那不是错位）。

    三条同时成立，才把这个公共前缀切下来填进空列。
    """
    if len(recs) < 10 or len(header) < 2:
        return recs
    for ci, col in enumerate(header[:-1]):
        empties = [i for i, r in enumerate(recs) if not str(r.get(col, "")).strip()]
        # 门槛按比例，不用固定 10：一份 13 行的短名单只有 2 行错位（15%），
        # 固定阈值会让它永远修不了。5% 或 3 行取小者，配合下面两道保护判据，
        # 误伤概率很低（那两道要求右邻列有稳定前缀，且该前缀不出现在非空行里）。
        if len(empties) < min(3, max(1, int(len(recs) * 0.05))) \
                or len(empties) > len(recs) * 0.5:
            continue
        nxt = header[ci + 1]

        # **先从"同一列已有的取值"里找。** 这是最稳的判据，而且完全通用：
        # 空值行被挤到右边的内容，开头一定是这一列本来就有的某个取值。
        # 实测教育部立项名单：85 条空值横跨「民族学与文化学」和「新闻学与传播学」
        # 两个学科，全表求公共前缀时第一个字就分叉，判据直接失效；
        # 而拿非空行的 21 个学科名去匹配，85 条全部命中。
        # 按长度降序匹配，避免「经济学」抢走「理论经济学」。
        known = sorted({str(r.get(col, "")).strip() for r in recs
                        if str(r.get(col, "")).strip()}, key=len, reverse=True)
        fixed = 0
        for i in empties:
            v = str(recs[i].get(nxt, "")).strip()
            for k in known:
                if len(k) >= 2 and v.startswith(k) and len(v) > len(k):
                    recs[i][col] = k
                    recs[i][nxt] = v[len(k):].strip()
                    fixed += 1
                    break
        if fixed:
            continue

        # **再退一步：按首字分桶，桶内求公共前缀。**
        # 适用场景是"整个学科都错位了"—— 实测教育部立项名单里
        # 「民族学与文化学」和「新闻学与传播学」两个学科的**全部**记录
        # 都被挤进了项目名称，这一列里根本没有它们的正确取值可参照，
        # 所以上一条"从已有取值匹配"必然落空。
        # 而空值行按首字一分桶，两个学科立刻分开，桶内前缀都是 7 个字。
        # 保护条件：该前缀在非空行的同一列里作为开头出现得很少
        # （否则它只是标题的常见开头，比如所有课题都以"基于"开头）。
        buckets: dict[str, list[int]] = {}
        for i in empties:
            v = str(recs[i].get(nxt, "")).strip()
            if len(v) >= 5:
                buckets.setdefault(v[0], []).append(i)
        others_txt = [str(r.get(nxt, "")).strip() for i, r in enumerate(recs)
                      if i not in set(empties)]
        for _, idxs in buckets.items():
            if len(idxs) < 8:
                continue
            vals_b = [str(recs[i].get(nxt, "")).strip() for i in idxs]
            pre = vals_b[0]
            for v in vals_b[1:]:
                k = 0
                while k < len(pre) and k < len(v) and pre[k] == v[k]:
                    k += 1
                pre = pre[:k]
                if len(pre) < 3:
                    break
            if len(pre) < 3:
                continue
            hit_others = sum(1 for v in others_txt if v.startswith(pre))
            if hit_others > len(idxs) * 0.2:
                continue
            for i in idxs:
                v = str(recs[i].get(nxt, "")).strip()
                if v.startswith(pre) and len(v) - len(pre) >= 4:
                    recs[i][col] = pre
                    recs[i][nxt] = v[len(pre):].strip()
            fixed += len(idxs)

        # 兜底：同列没有任何非空值时，退回"公共前缀"（要求 ≥3 字，
        # 且该前缀不出现在非空行开头 —— 否则它只是标题的常见开头）。
        vals = [str(recs[i].get(nxt, "")).strip() for i in empties]
        vals = [v for v in vals if len(v) >= 3]
        if len(vals) < min(3, max(1, int(len(recs) * 0.05))):
            continue
        pre = vals[0]
        for v in vals[1:]:
            k = 0
            while k < len(pre) and k < len(v) and pre[k] == v[k]:
                k += 1
            pre = pre[:k]
            if len(pre) < 3:
                break
        if len(pre) < 3:
            continue
        others = [str(r.get(nxt, "")).strip() for i, r in enumerate(recs)
                  if i not in set(empties) and str(r.get(col, "")).strip()]
        if others and sum(1 for v in others if v.startswith(pre)) > len(others) * 0.1:
            continue
        for i in empties:
            v = str(recs[i].get(nxt, "")).strip()
            if v.startswith(pre) and len(v) > len(pre):
                recs[i][col] = pre
                recs[i][nxt] = v[len(pre):].strip()
    return recs


def _merge_truncated_values(recs: list[dict], header: list[str]) -> list[dict]:
    """同一列里"半截值"归并到完整值。

    ## 解决什么

    PDF 表格列宽不够时，单元格里的文字会**折成两行**。词级填格按坐标收词，
    如果两行的 y 落在不同的表格行里，就只收到第一行，第二行落到右边一列：

        原文：  区域国别学和 / 国际问题研究        （同一格，折两行）
        抽出：  学科 = `区域国别学和`，课题 = `国际问题研究大国崛起…`

    同一列里同时存在完整值和半截值，就是这件事的直接证据。

    ## 判据

    ① `短` 是 `长` 的真前缀，且 `短` 长度 < `长` 的 85%（不是缩写，是被截断）；
    ② `长` 在这一列里出现得够多（≥3 次），排除偶然；
    ③ 归并只改这一列，不动其他列。

    实测 2024 国社科一般项目：`区域国别学和`（26 条）归并到
    `区域国别学和国际问题研究`（49 条），归并后 75 条，和原文一致。

    **不处理"完整值 + 尾巴"那一种**（`区域国别学和国际问题研究题目略`）——
    那需要把尾巴还给相邻列，风险更高，单独看。
    """
    if not recs or not header:
        return recs
    from collections import Counter

    for col in header:
        vals = [str(r.get(col, "")).strip() for r in recs]
        cnt = Counter(v for v in vals if v)
        if len(cnt) < 2:
            continue
        uniq = list(cnt)
        mapping: dict[str, str] = {}
        for short in uniq:
            # **必须选最短的那个完整值。** 一列里可能同时有
            # `区域国别学和`、`区域国别学和国际问题研究`、
            # `区域国别学和国际问题研究题目略` 三个值，半截值同时是后两个的前缀。
            # 取"第一个匹配"会看遍历顺序，实测把 26 条并进了带尾巴的那个（57 条），
            # 而正确的目标是中间那个（26 条）。
            cands = [l for l in uniq
                     if l != short and l.startswith(short)
                     and len(short) < len(l) * 0.85 and cnt[l] >= 3]
            if cands:
                mapping[short] = min(cands, key=len)
        if not mapping:
            continue
        for r in recs:
            v = str(r.get(col, "")).strip()
            if v in mapping:
                r[col] = mapping[v]
    return recs


def _split_overlong_values(recs: list[dict], header: list[str]) -> list[dict]:
    """把"完整值 + 短尾巴"切开，尾巴还给右邻列。

    ## 解决什么

    同一次折行，另一种落法：**尾巴也进了同一格**。

        原文：  区域国别学和国际问题研究   ← 学科格
                题目略                     ← 课题格（原文就写的"题目略"，表示省略）
        抽出：  学科 = `区域国别学和国际问题研究题目略`，课题 = 空

    ## 判据（三条同时成立才切）

    ① 该值是**另一行已有值**的超串，多出来的部分 ≤ 5 字；
    ② **右邻列这一行是空的**（说明内容被吸过来了，不是本来就有两个字段）；
    ③ 多出来的部分不以常见虚词结尾（防止把 `研究` 这种词尾当尾巴切掉）——
       实际用的是"右邻列必须为空"这一条，已经足够严。

    实测 2024 国社科一般项目：8 行 `区域国别学和国际问题研究题目略` →
    学科 `区域国别学和国际问题研究` + 课题 `题目略`。
    """
    if not recs or len(header) < 2:
        return recs
    from collections import Counter

    for ci, col in enumerate(header[:-1]):
        nxt = header[ci + 1]
        vals = [str(r.get(col, "")).strip() for r in recs]
        cnt = Counter(v for v in vals if v)
        known = [v for v, n in cnt.items() if n >= 3]
        if len(known) < 2:
            continue
        for r in recs:
            v = str(r.get(col, "")).strip()
            if not v or str(r.get(nxt, "")).strip():
                continue          # 右邻列有值，说明不是被吸过来的
            for base in sorted(known, key=len, reverse=True):
                if base == v or not v.startswith(base):
                    continue
                tail = v[len(base):].strip()
                if not (2 <= len(tail) <= 5):
                    continue
                r[col] = base
                r[nxt] = tail
                break
    return recs


def _from_tables(model: DocumentModel) -> list[RecordSet]:
    """显式表格 + 竖排还原表格，统一走同一条记录化流程。

    竖排还原（见 vlayout）产出的 TableBlock 与解析器给出的结构完全一致，
    所以不需要第二条代码路径 —— 分成两套处理，两边的单元格清洗规则
    迟早会漂移，这是本项目已经吃过一次亏的地方（单位表分成两份）。
    """
    blocks = _merge_table_continuations(list(model.tables or []))
    n_explicit = len(blocks)          # 合并后的显式表格数（竖排还原的排在后面）
    blocks.extend(_vertical_blocks(model))
    out: list[RecordSet] = []
    for i, tb in enumerate(blocks):
        rows = [[_clean_cell(c) for c in r] for r in tb.rows if any(str(c).strip() for c in r)]
        if len(rows) < 2:            # 表头 + 至少 1 条记录
            continue
        header = rows[0] if _looks_header(rows[0]) else [f"列{j+1}" for j in range(len(rows[0]))]
        body = rows[1:] if _looks_header(rows[0]) else rows
        width = len(header)
        header = [h or f"列{j+1}" for j, h in enumerate(header)]
        # 表头没识别出来时，**第一列按「项目」命名**：中文表格的第一列
        # 几乎总是行标签（`营业收入`/`营业成本`/`货币资金`），而 `列1`
        # 这个占位名会让图标题变成「列1 的分布」，读者不知道在说什么。
        # 这是**通用版式**假设，不是领域词表 —— 换成任何中文表格都成立。
        # 数值列不受影响（`_profile` 按内容判类型，不看列名）。
        if header and header[0].startswith("列") and len(rows) > 1:
            first_vals = [str(r[0]).strip() for r in rows if r and str(r[0]).strip()]
            if first_vals and not any(looks_numeric(v) for v in first_vals[:5]):
                header[0] = "项目"
        # 行宽自检。合并单元格（rowspan）在 Markdown 里表现为空单元格，
        # 正常情况下行宽会不一致 —— 这本身没错，但**一旦解析器把空格当垃圾丢掉**，
        # 结果就是整行左移一格，而所有数值仍然"能在原文里找到"、图仍然画得出来。
        # 所以这里不假装没事，而是把"补了几行"记下来，让报告显式标注。
        widths = sorted({len(r) for r in rows})
        short = sum(1 for r in body if len(r) < width)
        long_ = sum(1 for r in body if len(r) > width)
        recs = []
        for r in body:
            if len(r) < width:
                r = r + [""] * (width - len(r))
            rec = {header[j]: _norm_value(r[j]) for j in range(width)}
            if any(v for v in rec.values()):
                recs.append(rec)
        # 只剩 1 条记录的表格不能直接扔 —— 名单类文档整份可能就 1 条
        # （2025 教育部西藏项目名单 = 表头 + 1 行）。扔掉等于整份文档 0 事实，
        # 多文件合并时那一份还会**静默消失**。图表层有自己的小样本闸门，
        # 1 条记录画不出图；但明细表和合并必须看得到它。
        # 两列的键值对框不算表（`股票简称 | 药易购` 那种），仍然排除。
        if not recs or (len(recs) == 1 and width < 3):
            continue
        recs = _repair_trailing_code(recs, header)
        recs = _repair_shifted_column(recs, header)
        # **顺序不能反：先切开，再归并。**
        # 一列里同时有 `区域国别学和`(26)、`区域国别学和国际问题研究`(49)、
        # `区域国别学和国际问题研究题目略`(8) 三个值时：
        #   先归并 → 13 字那个也是 17 字那个的前缀（13 < 17×0.85），
        #            会被判成"半截值"并进带尾巴的，正确值反而被吃掉（实测 49 → 57）；
        #   先切开 → 带尾巴的拆回 13 字 + `题目略`，
        #            归并时只剩两个候选，最短的胜出。
        recs = _split_overlong_values(recs, header)
        recs = _merge_truncated_values(recs, header)
        caption = (getattr(tb, "caption", "") or "").strip()
        # 有标题就用标题。竖排还原的表早就这么做；**Excel 的工作表名现在也走这条路** ——
        # 「资产负债表 / 利润表 / 现金流量表」是读者理解这张表的第一信息，
        # 换成「表格 3：项目 / 期末余额 / 期初余额 / 列4」反而认不出来。
        if caption:
            name = f"表格 {i+1}：{caption}"
            note = (f"由竖排单元格还原，共 {len(recs)} 条记录、{width} 个字段"
                    if i >= n_explicit else
                    f"共 {len(recs)} 条记录、{width} 个字段")
        else:
            name = f"表格 {i+1}：{ ' / '.join(h for h in header[:4]) }"
            note = f"共 {len(recs)} 条记录、{width} 个字段"
        warn = ""
        if len(widths) > 1:
            detail = "、".join(str(w) for w in widths)
            warn = (f"行宽不一致（{detail} 格），已按表头 {width} 列补齐"
                    f"{f' {short} 行' if short else ''}"
                    f"{f'、截断 {long_} 行' if long_ else ''}"
                    "。若原文含合并单元格，请核对列名与内容是否对齐。")
            # 注意：只放进 warn，不重复拼进 note —— 报告里 note 和 warn 是两处显示，
            # 拼进去会同一句话说三遍（角标 + note + 告警框）。
        rs = RecordSet(
            name=name,
            source="table",
            columns=header,
            rows=recs,
            note=note,
            warn=warn,
        )
        _profile(rs)
        out.append(rs)
    return out


# ---------------------------------------------------------------- 通道 C：叙述句三元组

def _subject_type(word: str, vocab: dict[str, str]) -> str:
    return vocab.get(word, "other")


def _build_vocab(ents: dict) -> dict[str, str]:
    vocab: dict[str, str] = {}
    for key, label in (("orgs", "机构"), ("places", "地名"), ("persons", "人物")):
        for e in (ents or {}).get(key) or []:
            name = (e or {}).get("name") if isinstance(e, dict) else str(e)
            if name and len(name) >= 2:
                vocab[name] = label
    return vocab


def _subject_agreement(rule_subs: list[str], llm_subs: list[str | None]) -> float:
    """规则主体与大模型主体的一致率（按需探测用）。

    判定为"一致"要同时满足包含关系与长度接近：
    规则给"加值"、大模型给"第一产业增加值" —— 字面包含，但"加值"是截断碎片，
    长度只占 2/7，不能算一致。反过来"国内生产总值" vs "全年国内生产总值"算一致。
    """
    judged = 0
    agree = 0
    for r, s in zip(rule_subs, llm_subs):
        if not s:
            continue                      # 大模型也没答出来，这条不作判断依据
        judged += 1
        r = (r or "").strip()
        if not r:
            continue                      # 规则没抓到 → 明确的不一致
        if r == s or (r in s and len(r) >= len(s) * 0.6):
            agree += 1
    return agree / max(1, judged)


# 规则主体是不是"碎片"（被腰斩的谓词残段 / 拖进了数字的半句话）。
# 只在**大模型主动弃权**时用它做闸门，不参与正常路径。
# 判据是闭类虚字与数字，不是领域词表 —— 别往里加业务名词。
_FRAGMENT = re.compile(r"\d|[已将共均达逾约]|意味着|超过|分别|累计|左右|亿元|万元")


def _looks_fragment(subj: str) -> bool:
    s = (subj or "").strip()
    if not s:
        return True
    return len(s) > 22 or bool(_FRAGMENT.search(s))


def _strip_footnote(text: str) -> str:
    """去掉脚注序号 `[2]` `［3］`。

    正式文档（统计公报、白皮书）大量带脚注，序号紧跟在名词后面，
    规则会把"国内生产总值[2]"截成"值[2]"并当成主体名 ——
    于是"主体排名"第一名是 `值[2]`。这是带脚注文档上的系统性缺陷。
    """
    return _FOOTNOTE_RE.sub("", text or "")


def _strip_trailing(w: str) -> str:
    """反复剥掉窗口最右端的谓词 / 时间 / 比较残尾（最长匹配优先）。"""
    for _ in range(4):
        m = _TAIL.search(w)
        if m and m.end() == len(w):
            w = w[:m.start()]
            continue
        m = _CMP_TAIL.search(w)
        if m and m.end() == len(w):
            w = w[:m.start()]
            continue
        break
    # 负数残尾：`净利润为-28,000.00` 的数值起点在 `2`，左窗口末尾留着一个 `-`。
    # 那个 `-` 是**数值自己的符号**（由方向建模负责），不是主体的一部分。
    # 只剥"前面不是数字"的孤立符号 —— `20-` 的 `-` 是区间连接符，
    # 由 `_RANGE_TAIL` 连同另一端一起处理，这里不能先吃掉它。
    w = re.sub(r"(?<![0-9])[-+＋－]\s*$", "", w)
    # 多数字句里窗口可能捕获"另一个数字"的左侧（"食品价格上涨0.9%，环比…"），
    # 剥掉尾部孤立即数字 + 紧邻谓词，避免把"0.9"误当主体一部分。
    # 前视守卫：字母后面的数字是**型号**（`清音M2`、`悦听Pro7`），不能剥；
    # 只有紧跟在汉字/标点后的裸数字才是"上一个数值的残尾"。
    w = re.sub(r"(?<![A-Za-z])[0-9][0-9.]*%?$", "", w)
    m = _TAIL.search(w)
    if m and m.end() == len(w):
        w = w[:m.start()]
    return w


def _rightmost_run(w: str) -> str:
    """取窗口里由 CJK / 字母 / 数字 组成、被标点或空白界定的最右一段。

    不再用单字边界切分 —— 标点才是句子里最可靠的名词边界。
    的 / 得 / 之 视为隐性断点（"XX的Y"里 Y 才是名词段）。

    **「地」不能当断点**：它既是状语标记（"快速地增长"），也是大量名词的首字
    （地方/地区/地质/地产）。当成断点会把 `地方高校立项` 切成 `方高校立项` ——
    实测统计公报与教育类文档里这条错误很稳定。
    """
    runs = re.findall(r"[^，。；：、（）()%—\s的得之]+", w)
    return runs[-1] if runs else ""


def _strip_preamble(cand: str) -> str:
    """剥掉左侧的纯连接词前缀（"本年度共收到申报项目" → "申报项目"）。

    只切 `_PREAMBLE` 里的字，绝不碰"全国 / 全年 / 增加值"这类成词首字。
    """
    while len(cand) > 2 and cand[0] in _PREAMBLE:
        cand = cand[1:]
    return cand


# ---- 倍数 / 占比 / 比率 表达式的结构化主体 ----
# 国际时政、经济评论类文本里，数值常出现在 "X的N倍" / "GDP的3.5%" / "提高5倍"
# 这类结构，主语在数值左侧较远、且被"的/至/比"隔开。旧的三段式（取最右名词段）
# 要么截到"GDP"、要么整段超长被丢弃，于是主体全空。
# 这里用结构性规则直接还原主语，**不写任何领域词表**，只认语法骨架
#（触发词：倍数"倍"、占比"%"；定位词：约为/相当于/调高至/提高/增幅…）。
# 仅当 unit 为 倍 / % 且确实存在明确结构时才触发，普通统计公报句不会误触。
_SEP = "。；：，、"
# 左端纯功能词前缀（绝不含 日/本/国/中/韩/经/济 等地名或主体首字，
# 否则会把"日本防卫费""经济平均增长率"这类合法主语切碎）。
_FUNCW = set(
    "将把被由从向给对与和及在如为是占据按以所已会能可应需让另并至自而则且或但也都才又再很更最不无有"
)


def _last_sep(s: str, pos: int) -> int:
    """返回 s[0:pos) 中最后一个分隔符下标（没有则返回 -1）。"""
    best = -1
    for c in _SEP:
        p = s.rfind(c, 0, pos)
        if p > best:
            best = p
    return best


def _last_funcw(s: str, pos: int) -> int:
    """返回 s[0:pos) 中最后一个功能词下标（没有则返回 -1）。"""
    best = -1
    for w in _FUNCW:
        p = s.rfind(w, 0, pos)
        if p > best:
            best = p
    return best


def _clean_expr_subject(s: str) -> str:
    """清理结构化主语：去尾部触发词/度量词/时间修饰，再去左端纯功能词前缀。"""
    for _ in range(3):
        new = re.sub(
            r"(?:却仅|仅为|达到|达|了|的|增长率|增幅|增速|占比|比重|涨幅|降幅|"
            r"每年|年均|每月|各[一二三四五六七八九十]?|同比|环比|"
            r"约为|相当于|等于|占|达|约达|调高至|提高至|提至|升至|达至|达到|"
            r"提高|增加|上涨|提升|扩大|增长|上升|下调|下降|减少|降低|翻|涨|跌)$", "", s)
        if new == s:
            break
        s = new
    while len(s) > 2 and s[0] in _FUNCW:
        s = s[1:]
    return s.strip()


def _expr_subject_from(clause: str, trigs: list[str], use_funcw: bool) -> str:
    """在 clause 里找最后一个触发词 trig，主语取它左侧、且夹在
    （分隔符 / 功能词）之后的那段名词。命中且长度合格就返回。"""
    for trig in trigs:
        idx = clause.rfind(trig)
        if idx == -1:
            continue
        if use_funcw:
            start = _last_funcw(clause, idx) + 1
        else:
            start = max(_last_sep(clause, idx), _last_funcw(clause, idx)) + 1
        cand = clause[start:idx]
        s = _clean_expr_subject(cand)
        if 2 <= len(s) <= 20:
            return s
    return ""


def _resolve_expr_subject(sent: str, start: int, raw: str, unit: str) -> str:
    """倍数 / 占比 表达式的结构化主体还原；无明确结构时返回空串（交回通用逻辑）。"""
    end = start
    bnd = 0
    for ch in "。；：":
        p = sent.rfind(ch, 0, end)
        if p > bnd:
            bnd = p + 1
    clause = sent[bnd:end] + raw             # 把数值本身并进来，便于锚定
    if unit == "倍":
        s = _expr_subject_from(clause, ["约为", "相当于", "等于", "占", "达", "约达"], False)
        if not s:
            s = _expr_subject_from(
                clause,
                ["提高", "增加", "上涨", "提升", "扩大", "增长", "上升", "下调",
                 "下降", "减少", "降低", "翻", "涨", "跌"], True)
        return s
    if unit in ("%", "占比(%)"):
        # 主语本身以"增长率/增幅/增速/占比/比重/涨幅/降幅"收尾（"X增长率却仅Y%"）
        for noun in ("增长率", "增幅", "增速", "占比", "比重", "涨幅", "降幅"):
            idx = clause.rfind(noun)
            if idx == -1:
                continue
            sep = _last_sep(clause, idx)
            cand = clause[sep + 1: idx + len(noun)]
            s = _clean_expr_subject(cand)
            if 2 <= len(s) <= 20:
                return s
        # "X(调高至/提高至/占/达到)Y的N%"，主语是 X
        return _expr_subject_from(
            clause, ["调高至", "提高至", "提至", "升至", "达至", "占", "达到"], False)
    return ""


# 分句边界。**半角逗号只有"不是千分位"才算边界**：
#   `18,444.61万元到24,444.61 万元，同比减少32.68%`
# 前两个逗号后面恰好是三位数字，是千分位；最后那个全角逗号才是分句。
# 混在一起切会把 `18,444.61` 切成 `444.61` —— 回指链整条断掉，
# 业绩预告里 32.68% 的主体因此一路错到「同向减亏」。
#
# 这是千分位逗号的**第二个**坑。第一个是把它当小数点（`173,931.47万元`
# 被缩水四个数量级）。同一个符号在两处各咬一次，说明"数字里的标点"必须
# 统一在一个地方处理。
#
# 两处用的集合**故意不同**：
#   `_left_clause` 含冒号 —— 表单字段名 `预算金额（元）：320000` 的冒号是边界；
#   回指不含冒号 —— 中文表单的冒号是"字段名标记"，按它切会把期限词切掉
#   （`合同履约期限：三年` 曾经因此抽不出）。
_CLAUSE_BREAK_L = re.compile(r"[。；：，]|,(?!\d{3})")
_CLAUSE_BREAK_P = re.compile(r"[。；，]|,(?!\d{3})")


def _left_clause(sent: str, num_start: int, max_len: int = 40) -> str:
    """数值左侧的"当前分句"：从最近句读边界（，。；：）截到数值之间。

    取代固定 16 字窗口。固定窗口有两个**语言层**缺陷，与文档类型无关：
      1. 长名词被从中间切断（化学原料和化学制品制造业 → 化学原料和化学）；
      2. 窗口越过句读边界，把上一个数值拖进来（"利用率为 73.1%，比上年下降 X"
         里 X 的主体变成"利用率为73.1"）。
    按句读边界截断是通用结构判据：一个数值的主体不会跨过分号/句号/逗号。
    注意 **不按「、」截断** —— 并列项（"帐篷、折叠床、棉被"）要留给 `_rightmost_run`
    取最靠近数值的那一项。
    """
    left = sent[:num_start]
    cut = 0
    for m in _CLAUSE_BREAK_L.finditer(left):
        cut = m.end()
    seg = left[cut:]
    if len(seg) > max_len:          # 无标点超长句：只留尾部，避免噪声
        seg = seg[-max_len:]
    # 区间右端：把"另一端 + 连接符"从窗口里剥掉。
    # "250～300毫米" 取 300 时窗口尾部是 "250～"，不剥就会得到主体 `250～`；
    # "20-25公里" 同理得到 `蔷琵将以每小时20-`。区间两端都是原文真数（gold 也两端都标），
    # 所以不能整条丢，只能把另一端的残段剥掉。
    seg = _RANGE_TAIL.sub("", seg)
    return seg


# ---------------------------------------------------------------- 数量词右邻名词
#
# 中文数量结构的绑定顺序是「数 → 量词 → 名词」，数值的**中心语在右边**：
#   `8 个城市` / `326 家中小企业` / `60 名学习者` / `3 起未遂事件` / `4800 个音节`
# 而 `_pick_subject` 历来只看左边窗口，于是这些句子的主体取到的是谓语
# （`通过对` `查明` `覆盖` `研究采集了`）—— 纯规则主体得分被这一类拖住。
#
# 判据只用"量词"这个**语法闭类**（几十个，可穷举，与领域无关），
# 不碰任何业务名词。量词后若是"…的+名词"，取"的"之后（`60 名母语为英语的学习者`
# → 学习者）；若是时间/期限类（`5 个工作日内`）则放弃，交回原逻辑。
_CLF_WORDS = (
    "个工作日|个|家|名|位|次|起|种|份|项|条|台|套|辆|只|张|间|所|篇|部|场|届|批|"
    "户|件|支|块|片|座|架|艘|枚|粒|颗|棵|株|头|匹|吨|公斤|千克|克|米|千米|公里|"
    "平方米|立方米|千瓦|度|升|毫升|人"
)
_CLF_RE = re.compile(
    r"^\s*(?:[0-9][0-9.,]*|[一二三四五六七八九十百千两]+)?\s*(?:万|亿|千)?\s*"
    r"(?:" + _CLF_WORDS + r")\s*"
    r"([^\s，。；：、（）()《》「」0-9%％]{2,10})"
)
# 量词后面紧跟这些 → 那是期限/范围的尾巴，不是名词中心语（`5 个工作日内`）。
_CLF_TAIL_STOP = ("内", "后", "以内", "之内", "以上", "以下", "左右", "之多", "之余",
                  "左右", "起", "止", "余", "来")


def _is_clean_noun(text: str) -> bool:
    """这段文字像不像一个**光杆名词短语**。

    判据用词性（jieba），不是词表：只要出现数词/代词/介词/连词/助词/副词，
    它就不是名词短语 —— `位居首位`（首位/m）、`位列第二`（第二/m）、
    `落地在这一领域`（在/p、这/r、一/m）都会被挡掉，而
    `未遂事件`（未遂/v + 事件/n）、`最大起飞重量`（最大/a）照常放行。

    为什么不用"首词是动词就否决"：`未遂事件` 的首词也是 v，会被误杀。
    这条规则是被 `1860 项位居首位` 打出来的 —— 量词后抓到的是谓语，
    主语在数值左边（北京市）。
    """
    flags = {f for w, f in posseg_cut(text or "")
             # 单字数词不算：jieba 会把 `零碳` 切成 `零/m + 碳/n`，
             # 于是"国家级零碳园区"被判成含数词而整条否决。
             # 真正要挡的是 `首位/m`、`第二/m` 这类多字数词。
             if not (f == "m" and len(w) == 1)}
    return not (flags & _NON_NOUN_FLAGS)


@lru_cache(maxsize=4096)
def _is_clean_noun_cached(text: str) -> bool:
    return _is_clean_noun(text)


def _subject_after_classifier(sent: str, num_start: int) -> str:
    """数量词右邻的名词中心语；取不到就返回空串。

    `num_start` 是**数字本身**的起点（不是数值+单位的终点）——
    `NUM_RE` 会把 `8 个` 整段匹配下来，用终点定位就越过了量词，
    这正是第一版没触发的原因。

    只在紧邻处找，不做长距离搜索：中心语与量词之间只可能隔一个"的"字定语，
    隔远了就不是这个数的中心语了。
    """
    m = _CLF_RE.match(sent[num_start: num_start + 20] if num_start < len(sent) else "")
    if not m:
        return ""
    noun = m.group(1)
    # 「的」两侧谁是中心语，看**左边是不是一个干净的指称**：
    #   `326 家中小企业的问卷调查` → 左边是名词（中小企业），右边换了话题 → 取左
    #   `60 名母语为英语的学习者`   → 左边含系词（为），是定语从句 → 取右
    # 第一版一律取"的"之后，于是"326 家中小企业"被切成了「问卷调查与」。
    if "的" in noun:
        before, after = noun.split("的", 1)
        noun = after if re.search(r"[为是有在]", before) else before
    # `城市为研究对象` → 城市：`为/是` 是系词，出现在名词后面就把谓语切掉
    noun = re.split(r"[为是]", noun, maxsplit=1)[0]
    noun = noun.strip("的").rstrip("与和及或等")
    noun = _strip_footnote(noun).strip("的")
    if len(noun) < 2:
        return ""
    if any(noun.startswith(t) for t in _CLF_TAIL_STOP):
        return ""
    if noun in _SUBJECT_STOP or noun in _SUBJECT_STOP_WORDS or noun.isdigit():
        return ""
    if any(ch in "，。；：、（）()/%—" for ch in noun):
        return ""
    for v in _SUBJECT_TAIL_VERB:
        if noun.endswith(v):
            return ""
    if not _is_clean_noun_cached(noun):
        return ""
    return noun


def _subject_from_prev_clause(sent: str, start: int,
                              vocab: dict[str, str]) -> tuple[str, str]:
    """增速 / 变动量的主体在**上一个分句**里。

    `公司实现营业收入 48.6 亿元，同比增长 23.7%` —— 23.7 的主体是「营业收入」，
    而它所在的分句只有一个谓词（同比增长）。这类句子在统计公报、财报里是主流写法，
    只看当前分句必然落成（未指明）或截到谓语上（实测出现过「人增加」「经扩张」）。

    判据是结构性的：数值带方向（涨/跌/提高/降低）且当前分句抽不出主体时，
    回到上一个分句，取**最后一个数值左边的名词段** —— 增速说的是那个量。
    没有方向词时不走这条路（水平值的主体在本分句里，跑远了会张冠李戴）。
    """
    head = sent[:start]
    end = len(head)
    # 往回最多看 3 个分句。统计公报常见三连：
    # `经费 39288.2 亿元，比上年增加 2961.3 亿元，增长 8.2%` ——
    # 8.2 紧邻的分句（比上年增加…）没有主体，主体在再往前一个分句。
    # 只回溯不分句（句读里含「。」，不会跨句）。
    for _ in range(5):
        cut = 0
        for m in _CLAUSE_BREAK_P.finditer(head, 0, end):
            cut = m.end()
        seg = head[cut:end].strip()
        end = cut - 1
        if not seg:
            continue
        # 纯状语分句不是主体来源，跳过（`与上年同期（法定披露数据）相比`、
        # `按可比口径计算`）。判据是**首字是介词/连词** —— 语言封闭类。
        # 不跳过的话 `_pick_subject` 会从"与上年同期相比"里抽出「上年同期相」，
        # 把回指链在第 3 轮截断，真正的「营业收入」永远够不到。
        if seg[0] in "与对在从据按因为由将":
            continue
        nums = list(_NUM_RE.finditer(seg))
        if nums:
            subj, st = _pick_subject(_left_clause(seg, nums[-1].start()), vocab)
        else:
            subj, st = _pick_subject(seg, vocab)
        if subj:
            return subj, st
    return "", "other"


# 并列列表的分隔符：`A、B 与 C`。只用于"枚举对齐"，不参与一般主体抽取。
_ENUM_SEP = re.compile(r"[、]|与|和|及")
_ENUM_MARK = re.compile(r"分别为|依次为")
_ENUM_MARK2 = re.compile(r"分别是|依次是")


def _enum_subject(sent: str, start: int) -> str:
    """枚举句里，第 i 个数值的主体是第 i 个名字。

    两种语序都要认（产品评测、名单公示里极常见）：
      ① 值在前、名在后：`售价分别为 799、899、1099 元，分别是 A、B、C`
      ② 名在前、值在后：`A、B 与 C，…分别为 899、1099、799 元`
    只看结构（并列列表 + 标记词 + 数值列表），不依赖任何领域词表。
    """
    def _names(seg: str) -> list[str]:
        out = []
        for x in _ENUM_SEP.split(seg):
            x = _ENUM_MARK2.sub("", _ENUM_MARK.sub("", x)).strip(" ：:，,")
            if x:
                out.append(x)
        return out

    # ① 值在前、名在后
    for m in _ENUM_MARK.finditer(sent):
        tail = sent[m.end(): m.end() + 100]
        nums = list(_NUM_RE.finditer(tail))
        if not nums:
            continue
        for i, nm in enumerate(nums):
            if m.end() + nm.start() != start:
                continue
            after = sent[m.end() + nums[-1].end():]
            mm = _ENUM_MARK2.search(after)
            if mm:
                names = _names(re.split(r"[。；;]", after[mm.end():])[0])
                if i < len(names):
                    return names[i]
    # ② 名在前、值在后
    for m in _ENUM_MARK.finditer(sent):
        tail = sent[m.end(): m.end() + 100]
        nums = list(_NUM_RE.finditer(tail))
        if not nums:
            continue
        for i, nm in enumerate(nums):
            if m.end() + nm.start() != start:
                continue
            segs = re.split(r"[，,；;：:]", sent[:m.start()])
            # 从右往左找最近的、含 ≥2 项的并列列表（跳过「售价」这类单字段名）
            for seg in reversed(segs[-3:]):
                names = _names(seg)
                if len(names) >= 2 and i < len(names):
                    return names[i]
    return ""


def _pick_subject(window: str, vocab: dict[str, str],
                 sent: str | None = None, start: int | None = None,
                 raw: str = "", unit: str = "") -> tuple[str, str]:
    """在数值左侧窗口里挑"主体"。

    三段式（取代旧的"边界字切分"）：
      1. 实体最长匹配优先；
      2. 没有实体时，去掉窗口最右端的谓词 / 时间 / 比较残尾，
         再取标点界定的最右名词段；
      3. 剥掉左侧时间/连接词前缀，最后用结构判据过滤残缺 / 谓语碎片。

    在通用三段式之前，先用 `_resolve_expr_subject` 处理"倍数 / 占比"类表达式
    （"X的N倍""GDP的3.5%""提高5倍"）——这类主语被"的/至/比"隔开，
    通用逻辑要么截错、要么整段超长被丢弃。结构化命中即优先采用，未命中则回落通用逻辑。
    """
    if sent is not None and start is not None and unit:
        s = _resolve_expr_subject(sent, start, raw, unit)
        if s:
            return s, _subject_type(s, vocab)
    # 数量词右邻名词优先于实体匹配：`以长三角地区 8 个城市为研究对象` 里，
    # 实体匹配会给出「长三角地区」（地点），而这个数真正修饰的是「城市」。
    # 数量词与中心语是紧邻的语法绑定，比"窗口里出现过哪个实体"更可靠。
    if sent is not None and start is not None:
        s = _subject_after_classifier(sent, start)
        if s:
            return s, _subject_type(s, vocab)
    window = _strip_footnote(window)
    # 去掉各类引号（弯引号 / 直角引号 / 书名号）——它们只是标点，不是名词的一部分，
    # 留着会把"办理日本'绿卡'的费用"这类窗口切碎或粘连。语言层通用处理，不涉及业务词。
    window = re.sub(r"[‘’“”'\"「」『』《》〈〉]", "", window)
    best, best_len = "", 0
    for name, label in vocab.items():
        if name in window and len(name) > best_len:
            best, best_len = name, len(name)
    if best:
        return best, _subject_type(best, vocab)

    # 中文排版会在汉字与型号/数字之间插空格（`清音 M2 仅`），那个空格**不是词边界**。
    # 只在"汉字 ↔ 字母数字"的交界处去掉，避免把英文单词粘在一起。
    # 不去掉的话 `_rightmost_run` 会把 `清音 M2 仅` 的最右一段判成「仅」，
    # 主体直接落成（未指明）—— 实测 product_review 唯一那条未指明就是它。
    w = re.sub(r"(?<=[\u4e00-\u9fa5])\s+(?=[A-Za-z0-9])", "", window.strip())
    w = re.sub(r"(?<=[A-Za-z0-9])\s+(?=[\u4e00-\u9fa5])", "", w)
    # (0) `从 X 增/涨/降/减 到 Y`：Y 的主体在「从」之前。
    #     必须排在后面所有步骤之前 —— 否则会被当成"上一个数值的残尾"处理。
    mm = _FROM_CHANGE.search(w)
    if mm and mm.start() > 0:
        head = _strip_footnote(w[:mm.start()]).strip("，,、 ")
        if 2 <= len(head) <= 20 and head not in _SUBJECT_STOP:
            return head, "其他"
    # 后置中心语：`低于部门设定的 80% 目标` —— 数值后紧跟一个名词、且左窗口
    # 以「的」收尾时，那个名词才是中心语（目标），左窗口只是它的定语。
    # 只认"名词紧跟句读/句末"的形态，避免把 `0.5% 支付违约金` 里的动词短语吃进来。
    if sent is not None and start is not None and raw:
        right = sent[start + len(raw): start + len(raw) + 6]
        mm = re.match(r"^\s*([\u4e00-\u9fa5]{2,4})(?=[。，；,;]|$)", right)
        if mm and window.strip().endswith("的"):
            noun = mm.group(1)
            first_flag = next((f for _w, f in posseg_cut(noun)), "")
            if not first_flag.startswith("v") and _is_clean_noun_cached(noun):
                return noun, "其他"
        # `每日按应付金额的 0.5% 支付违约金` —— 数值后是「谓词 + 名词」时，
        # 名词才是这条事实的中心语（违约金），谓词只是它前面的动作。
        mm2 = re.match(
            r"^\s*(?:支付|缴纳|收取|扣除|赔偿|奖励|达到|完成|实现)\s*"
            r"([\u4e00-\u9fa5]{2,4})(?=[。，；,;]|$)", right)
        if mm2 and window.strip().endswith("的"):
            noun = mm2.group(1)
            if _is_clean_noun_cached(noun):
                return noun, "其他"
    # 括注必须在**切分前**去掉：`_rightmost_run` 把 （） 当边界，
    # `研究与试验发展（R&D）经费` 会只剩括号后的「经费」，
    # 而「经费」是泛称、被停用表挡掉 → 整条落成（未指明）。实测统计公报 16/201。
    w = re.sub(r"[（(][^）)]*[）)]", "", w)
    # `分别为广东（5510.4亿元）、江苏（4948.2亿元）` —— 数值在括号**内**时，
    # 括号前那个词就是主体。判据：最后一个「（」之后没有「）」（说明数值在括号里）。
    # 统计公报的"分地区看…分别为 X（值）、Y（值）"整类都靠这条。
    if "（" in w and w.rfind("（") > w.rfind("）"):
        head = w[:w.rfind("（")]
        seg = re.split(r"[，,；;：:]|分别为|依次为|、", head)[-1].strip()
        seg = re.sub(r"^(分别为|依次为)", "", seg).strip()
        if 2 <= len(seg) <= 8 and _is_clean_noun_cached(seg):
            return seg, "其他"
    # (1) 去掉尾部谓词 / 时间 / 比较残尾
    w = _strip_trailing(w)
    # (2) 取标点界定的最右名词段
    cand = _rightmost_run(w)
    if not cand:
        return "", "other"
    # (2b) 多数字句里主体常与"数值+单位"粘连（"钢材11817万吨""汽车306.3万辆"），
    #      剥掉尾部数字+量级单位，露出干净主体。仅当尾部带单位/百分号时才剥，
    #      避免误伤恰好以数字收尾的合法主体。
    cand = re.sub(r"[0-9][0-9.]*\s*[万亿]*(吨|辆|个|种|台|套|千瓦时|米|千米|公里|亿|元|毫升|升|%)",
                 "", cand)
    # (3) 去左侧时间前缀 + 谓词前缀 + 连接词前缀
    cand = _LEAD_PRED.sub("", cand)
    cand = _LEAD_TIME.sub("", cand)
    cand = _PREAMBLE_WORDS.sub("", cand)   # 先剥多字闭类虚词（其中/此外…）
    cand = _strip_preamble(cand)           # 再逐字剥单字连接词
    cand = _strip_footnote(cand)
    # 中文术语常带括注：`研究与试验发展（R&D）经费`、`投入强度（与营业收入之比）`。
    # 括注是修饰成分，不是主体本身 —— 不剥掉的话，后面的"含标点即残片"守卫
    # 会把整条判死，统计公报里这类主体全部落成（未指明）。实测 16/201。
    cand = re.sub(r"[（(][^）)]*[）)]", "", cand)
    cand = cand.strip("[]［］【】")
    cand = re.sub(r"[的地得]$", "", cand)
    # (4) 及物谓词把"外层主语+谓语"和"宾语"隔开，数值修饰的是宾语：
    #     `公司实现营业收入` → 营业收入。取最右一个谓词位置切。
    #     两道守卫都是必需的（都被真实文档打回过）：
    #       ① 切出来的尾巴以名词后缀字开头（`覆盖率` 在"覆盖"处切开只剩"率仅"）
    #          → 那个"谓词"其实是名词的一部分，不能切；
    #       ② 尾巴以副词开头（`增长最为迅猛` → "最为迅猛"）→ 那是谓语短语，不是名词。
    vpos = max((cand.rfind(v) for v in _VERB_OBJ), default=-1)
    # `>= 0` 而不是 `> 0`：谓词出现在**开头**时同样要切。
    # `实现每股收益` 的「实现」就在位置 0，写成 `> 0` 会整条跳过，
    # 主体落成「实现每股收益」（业绩快报实测）。
    # 切完的长度守卫仍在（`覆盖率` 切出「率」→ len<2 → 保留原词），
    # 所以放开左边界不会把名词切坏。
    if vpos >= 0:
        for v in _VERB_OBJ:
            if cand[vpos:].startswith(v) and len(cand) - vpos - len(v) >= 2:
                tail = cand[vpos + len(v):]
                if tail[0] in _NOMINAL_SUFFIX or tail[0] in _ADVERB_HEAD:
                    break
                cand = tail
                break
    if not (2 <= len(cand) <= 20):
        return "", "other"
    if cand in _SUBJECT_STOP or cand in _SUBJECT_STOP_WORDS or cand.isdigit():
        return "", "other"
    # 候选里带百分号 → 它是数值片段（"涨1.4%、"），不是主体
    if "%" in cand or "‰" in cand:
        return "", "other"
    # 以标点收尾 → 截断残缺（"1.0%—""涨4.2%、"），不是主体
    if cand[-1] in "、，,。;；:：":
        return "", "other"
    # 以动词收尾 → 截到的是谓语（"略回落""分别下降"），主语在它前面，不在它里面
    for v in _SUBJECT_TAIL_VERB:
        if cand.endswith(v):
            return "", "other"
    # 片段内部还含明显连接标点 → 不是干净名词
    if any(ch in "，。；：、（）()/%—" for ch in cand[1:]):
        return "", "other"
    # `声谷A3开启降噪后续航` → `声谷A3`：型号后面接谓语时，主体止于型号。
    # 型号（汉字 + 字母 + 数字）本身就是最有区分性的指称，后面的动作不属于它。
    m = re.match(r"^([\u4e00-\u9fa5]{1,4}[A-Za-z]+\d+)", cand)
    if m and len(cand) > len(m.group(1)) + 1:
        cand = m.group(1)
    return cand, "其他"


def _pick_metric(left: str, right: str, unit: str) -> str:
    for hint in _METRIC_HINT:
        if hint in left[-12:] or hint in right[:8]:
            return hint
    return _UNIT_METRIC.get(unit, "数值")


def _topic_subject(sent: str, num_start: int,
                   vocab: dict[str, str]) -> tuple[str, str]:
    """数值局部窗口抽不出主体时的兜底：取**句首主题**。

    中文叙述句常是"主题 + 数量 + 谓语"（"理学类项目 2870 项，占比 23.0%"
    "适用面积 30 至 60 平方米""机身尺寸为 380×290×620 毫米"），数字在句末，
    16 字左窗口够不到句首主语。这里取"句子开头到首个数字之前"的逗号片段，
    从右往左找第一个能成主语的（跳过"共计/占比"这类纯谓语片段）。
    """
    s = sent[:num_start]
    for ch in "。；：":
        p = s.rfind(ch)
        if p >= 0:
            s = s[p + 1:]
            break
    m = re.search(r"\d", s)                  # 主题在第一个数量之前
    if m:
        s = s[:m.start()]
    for seg in reversed(re.split(r"[，,；;、]", s)):
        subj, st = _pick_subject(seg, vocab)
        if subj and len(subj) >= 2:
            return subj, st
    return "", "other"


# 区间跨度：两端必须**都是数字**。
# 第一版写成"数值前后挨着 至/到 就算区间"，结果把中文里当动词用的"至/到"全误杀：
# "下降至 13.2 分钟""达到 92.3 亿元""增加到 1560 人" 被整条丢掉，
# 开发集 rows 231→206、召回 0.86→0.77。教训：判断"是不是区间端点"必须先看到另一端，
# 只看单侧符号一定会撞上同形虚词。
#
# 但**不能把区间整条丢掉**：开发集 gold 的口径是"区间两端各算一条事实"
# （`温差=1` 与 `温差=3` 同出自"1至3摄氏度"），整条丢会把 policy_document /
# science_entry 两份文档打成 0 行。所以区间值照抽，只把"另一端+连接符"从左窗口剥掉。
_RANGE_SPAN = re.compile(
    r"\d{1,9}(?:[.,]\d{1,3})?\s*[%％]?\s*(?:[~～—–]|至|到)\s*"
    r"\d{1,9}(?:[.,]\d{1,3})?\s*[%％]?"
    r"|\d{1,6}\s*[-－]\s*\d{1,6}(?=\s*(?:" + UNIT_PATTERN + r"))"
)

# 左窗口尾部的"区间另一端残段"：`250～` / `20-` / `1 至 ` / `30% 至 `
#
# 末尾的 `[-+＋－]?` 是给**负数区间**留的：业绩预告写的是
#   `净利润为-28,000.00万元到-22,000.00 万元`
# 第二个数的左窗口是 `…到-`，`-` 不属于空白，原来那个 `\s*$` 匹配不上，
# 于是整段没被剥掉 → 主体变成「到-」。补上之后两个端点都归到「净利润」。
_RANGE_TAIL = re.compile(
    # 数字部分必须同时吃下「千分位 + 小数」：`32,000.00万元到`
    # 老写法 `\d{1,9}(?:[.,]\d{1,3})?` 只允许**一个**分隔符，
    # 于是 `32,000.00` 匹配到 `32,000` 就停了，后面还剩 `.00万元到`，
    # 整条 `$` 匹配失败 → 残段没被剥 → 主体变成
    # `年前三季度实现营业收入为32,000.00万元`（业绩预告实测）。
    r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*[%％]?\s*"
    r"(?:" + UNIT_PATTERN + r")?\s*"
    r"(?:[~～—–]|至|到|[-－])\s*[-+＋－]?\s*$")


def _is_fragment(sent: str) -> bool:
    """这一段像"参数表的单元格"而不像完整句子：短、且没有句末标点。

    只给这类段配上文。叙述型文档的完整句子不需要 —— 配上文只会白烧 token，
    还可能把上一段的主体错误地吸过来。
    """
    t = (sent or "").strip()
    return bool(t) and len(t) <= 40 and not re.search(r"[。！？；!?;]", t)


def _looks_like_label(sent: str) -> bool:
    """这一段是"小标题/字段名"：像碎片段，且不含任何"数值+单位"。

    `裸机重量（带桨叶）[1]` → 标签（`[1]` 是脚注编号，不是度量值）
    `最大上升速度`         → 标签
    `DJI Mavic 3E：915 克` → 不是标签，是值行
    """
    return _is_fragment(sent) and not _NUM_RE.search(sent or "")


def _is_value_line(sent: str) -> bool:
    """这一行**几乎只有"数值+单位"**，是参数表/规格表的值行。

    `915 克` / `45 分钟[4]` / `长 221 毫米` / `DJI Mavic 3E：915 克`

    判据：去掉"冒号前的局部前缀"和所有数值片段后，剩下的实义汉字 ≤3 个
    （`长/宽/高/厚/重/深/径` 这类方向字不计 —— 它们是"哪一维"，不是主体）。
    这类行不可能自带主体，主体只可能在上一行的标签里。

    与 `is_bare_number` 的分工：那个要求**整行就是一个纯数字**（表单的
    `预算金额（元）：` 换行 `320000`）；这里放宽到"数字+单位"，因为规格表
    几乎不会写成裸数字（`915` 单独一行没有意义，`915 克` 才是事实）。
    """
    t = (sent or "").strip()
    if not t or not _NUM_RE.search(t):
        return False
    if "：" in t or ":" in t:                 # 只留冒号后的部分：`对角线：380.1 毫米`
        t = re.split(r"[：:]", t)[-1]
    # 括号里是条件/补充说明（`6000 米（空载飞行）`），不算主体字
    t = re.sub(r"[（(][^）)]*[）)]", "", t)
    t = _NUM_RE.sub("", t)
    t = re.sub(r"[（）()\[\]【】\s,，。.、\-—~～/|]+", "", t)
    t = re.sub(r"^[长宽高厚重深径]+", "", t)
    return len(re.findall(r"[\u4e00-\u9fff]", t)) <= 3


def _from_sentences(model: DocumentModel, vocab: dict[str, str],
                    cfg: "Config | None" = None) -> RecordSet:
    # 第一趟：只收集候选，不做去重。
    # 去重必须放在归位之后 —— 规则抽不出主体时全是"（未指明）"，
    # 去重键会因此把互不相干的事实合并掉，白损召回率。
    cands: list[dict] = []
    # 句子清单同时留给"模型抽取"通道用：那条通道要按句批量问，不能边遍历边问。
    sents: list[tuple[str, str]] = []          # [(章节, 句子)]
    # 碎片段的上文（小标题）。产品参数页、表单、规格表都是「标签在上、数值在下」，
    # 只送单句模型看不到标签 —— 技术规格那份文档 140 条数值、117 条主体（未指明）
    # 就是这么来的。这里把"最近一个小标题"带给模型。
    ctx_of: dict[str, str] = {}
    recent_label = ""
    for chapter, text in model.chapter_texts():
        if len(cands) >= _MAX_TRIPLES:
            break
        recent_label = ""
        for sent in split_sentences(text):
            if len(cands) >= _MAX_TRIPLES:
                break
            if len(sent) > 400:
                continue
            # 竖排表格的单元格（`1.2` / `-0.1%` / `7.7`）不是句子。
            # 放进来只能产出「主体=（未指明）／指标=涨跌幅／数值=1.2」这类
            # 无来源碎片；接上模型抽取后更糟 —— 模型会逐格提问，
            # 一份 PPI 公报从 73 行撑到 299 行。真正的数据由竖排还原
            # （vlayout）从表格通道给出，这里必须挡住。
            #
            # **但有一种裸数字是真事实**：表单/参数表的「标签在上、值在下」。
            #   预算金额（元）：
            #   320000
            # 上一条以冒号结尾就是它的标签，这个数的主体在上面。整段丢掉的
            # 代价是招标公告的预算金额、最高限价两条核心事实一条都抽不出（召回 0.29）。
            # 判据收紧到「上一条以冒号结尾」：竖排表格的数值列上一条通常也是
            # 数值或普通单元格，靠这个条件仍然挡得住，实测 PPI 公报行数未变。
            bare_ok = False
            if is_bare_number(sent):
                if recent_label and recent_label.rstrip().endswith(("：", ":")):
                    ctx_of.setdefault(sent, recent_label.rstrip("：:").strip())
                    bare_ok = True
                else:
                    continue
            # 碎片段记下"最近一个小标题"作上文；小标题本身没有数值，不产生事实。
            if bare_ok:
                pass                      # 已是"值行"，不再当标签
            elif _is_fragment(sent):
                if recent_label and recent_label != sent:
                    ctx_of.setdefault(sent, recent_label)
                if _looks_like_label(sent):
                    recent_label = sent
            else:
                recent_label = ""
            sents.append((chapter[:20], sent))
            if bare_ok:
                # **单位要从上文标签继承**：`预算金额（元）：` → 单位 元。
                # 不继承的话 `320000` 在 NUM_RE 眼里根本不是"数值+单位"，
                # 下面的 finditer 一条都匹配不到 —— 这正是招标公告预算金额、
                # 最高限价两条核心事实一条都抽不出来的原因（召回 0.29）。
                # 只放行**纯数字**（不含 %/单位符号）：`-0.1%` 这类竖排单元格
                # 仍然被 is_bare_number 挡在外面，避免 PPI 公报那种行数爆炸。
                mnum = re.fullmatch(r"[+-]?\d[\d,]*(?:\.\d+)?", sent.strip())
                mu = re.search(UNIT_PATTERN, recent_label or "")
                if mnum and mu:
                    v = float(mnum.group(0).replace(",", ""))
                    lbl = (recent_label or "").rstrip("：:").strip()
                    if v > 0 and lbl:
                        t = _subject_type(lbl, vocab)
                        cands.append({
                            "sent": sent, "raw": sent.strip(), "src": "规则",
                            "subj": lbl, "stype": "其他" if t == "other" else t,
                            "metric": _pick_metric("", "", mu.group(0)),
                            "value": v, "unit": mu.group(0), "dir": 0,
                            "period": "", "chapter": chapter[:20],
                        })
            # 两路数值命中合并成一张表，走**同一段**判据：阿拉伯数字（NUM_RE）
            # 与中文数字（CN_NUM_RE）。分成两段写的话，方向、主体、量纲、时期
            # 这些逻辑迟早会漂移 —— 这个项目已经因为"同一个口径写了两份"坏过五次
            # （单位表、数值正则、量纲、表格摊平、错例诊断）。
            hits: list[tuple[int, int, str, float | None, str]] = []
            for m in _NUM_RE.finditer(sent):
                v, u = parse_num(m)
                hits.append((m.start(), m.end(), m.group(0), v, u))
            for m in _CN_NUM_RE.finditer(sent):
                v, u = cn_parse(m, sent)
                if v is not None:
                    hits.append((m.start(), m.end(), m.group(0), v, u))
            # 期限通道：`3年` / `30日` 只有上下文能证明是期限时才算。
            # 上文（`合同履约期限：` 这种字段名）也算上下文 —— 表单式版式里
            # 值行自己是看不出期限的。
            for m in _DUR_RE.finditer(sent):
                v, u = dur_parse(m, sent, ctx_of.get(sent, ""))
                if v is not None:
                    hits.append((m.start(), m.end(), m.group(0), v, u))
            hits.sort()
            # 区间端点的继承状态：`-28,000.00万元到-22,000.00万元` 里的第二个数
            # 与第一个数之间**只有连接符**，说的是同一件事。
            prev_end, prev_subj, prev_stype = -1, "", "other"
            for start, end, raw, val, unit in hits:
                # 序数（第36届 / 第一名）不是度量值：数值紧跟在"第"之后 → 跳过整条。
                # 放在循环里逐条判，而不是改 NUM_RE 的 lookbehind——
                # 后者只会把"第36届"挪成"6届"，反而更糟。
                if sent[:start].rstrip().endswith("第"):
                    continue
                if val is None or val <= 0:
                    continue
                # 编号 / 代码 / 文号 后面的数字不是度量值。
                # `公告编号：2026-072` 会抽出 72.0、`证券代码：300107` 抽出 300107，
                # 指标退化成默认的「数值」—— 报告里就多一条"（未指明）数值 72"。
                # 判据是**字段名 + 冒号 + 纯编号**，不看数字本身长什么样，
                # 所以 `项目编号：2026-072，预算 500 万元` 里的 500 不受影响。
                if re.search(r"(?:编号|代码|文号|序号|证号|批号|电话|传真|邮编)"
                             r"[：:]\s*[\d\-—－]*$", sent[:start]):
                    continue
                # 去掉浮点噪声：`39288.2 亿元 × 1e8` 会得到 3928819999999.9995，
                # 直接写进报告非常难看，也会让同一个数在两次运行间"看起来不同"。
                # 10 位有效数字足以表达任何真实统计量，且能把尾数噪声抹平。
                val = float(f"{val:.10g}")
                # 分档标题（`12元区 | 糖醋排骨 鹌鹑蛋烧肉`）不是一条事实：
                # 它说的是"这一档的条目都卖 12 元"，逐条事实由后面的条目行
                # （`酱鸭 8元 糖醋排骨 12元`）给出。留着只会产出 51 条（未指明）。
                # 判据是版式而非词表：数值独占 `|` 左侧（去掉数值后 ≤3 字），
                # 说明它是这一栏的标题，条目都在另一侧。
                bar = sent.find("|")
                if bar > 0 and end <= bar and \
                        len(re.sub(r"[\d.,%％\s]", "", sent[:bar])) <= 3:
                    continue
                left = _left_clause(sent, start)
                right = sent[end: end + 8]
                # 方向 → 符号。`下降1.8%` 的 1.8 是"减少了 1.8"，数值必须带负号，
                # 否则与 gold / 任何人的读法都对不上，含跌价降幅的文档召回被系统性低估。
                # 判据只看紧邻数值的左窗口（可复核），且 `至/到/为/达` 收尾按水平值处理
                # —— "下降至13.2" 说的是"降到13.2"，签成 -13.2 就错了。
                dsign = sign_at(sent, start) or sign_of(left)
                if dsign < 0:
                    val = -val
                subj, stype = _pick_subject(left, vocab, sent, start, raw, unit)
                # 区间端点继承：与上一个数值之间**只有连接符**时，说的是同一件事。
                # `-28,000.00万元到-22,000.00 万元`、`32,000.00万元到38,000.00 万元`
                # —— 第二个端点重新抽主体只会得到「到-」或空串（业绩预告实测
                # 7/24 未指明全是这种）。判据是**两个数值之间的字符**，不看词表：
                # `2023年到2024年` 中间有「年」不算、`1240人增加到1560人` 中间有
                # 「人增加」也不算，所以不会把跨年对比误当区间。
                gap = sent[prev_end:start] if prev_end >= 0 else ""
                if prev_subj and re.fullmatch(r"[\s\-－~～—–至到]+", gap or ""):
                    subj, stype = prev_subj, prev_stype
                # 枚举句优先：第 i 个数值的主体是第 i 个名字。
                # `声谷 A3、悦听 Pro7 与清音 M2，…分别为 899、1099、799 元`
                # 左窗口只能看到「售价」，对齐后才能拿到真正的产品名。
                esub = _enum_subject(sent, start)
                if esub:
                    subj, stype = esub, _subject_type(esub, vocab)
                # 占比和增速一样，主体常常在**上一个分句**：
                # `理学类项目 2870 项，占比 23.0%` —— 23.0 说的是「理学类项目」。
                # 只看当前分句必然落成（未指明）。判据用单位而不是指标名，
                # 因为指标名是后面才算出来的，且 `%` 在水平/变动两种口径下都出现。
                if not subj and (dsign or unit in ("%", "％")):
                    # 增速/变动量：主体在**上一个分句**（`营业收入48.6亿元，同比增长23.7%`）。
                    # 必须排在"句首主题"之前：句首主题是整句的话题，
                    # 而增速说的是它紧邻的那个量。实测顺序反过来时，
                    # `节能降碳业务收入…同比增长1.19%` 的主体被夺成了
                    # 「新增节能服务面积」（更早一个分句里的量）。
                    subj, stype = _subject_from_prev_clause(sent, start, vocab)
                elif not subj and not _strip_trailing(left).strip("的了 "):
                    # 左窗口剥完**什么都不剩**（`预计将减亏`、`预计将`）——
                    # 说明这个分句里根本没有名词，主体一定在别处。
                    # 判据是"剥完为空"，不是"有没有方向词"：
                    # `预计将减亏9,100.60万元` 的 9,100.60 是金额不是增速，
                    # 上面那条按方向词触发的规则够不到它，于是落成（未指明）。
                    subj, stype = _subject_from_prev_clause(sent, start, vocab)
                if not subj:                 # 局部窗口够不到主语 → 取句首主题兜底
                    subj, stype = _topic_subject(sent, start, vocab)
                if not subj and (is_bare_number(sent) or _is_value_line(sent)):
                    # 参数表 / 表单的「标签在上、值在下」：这一行不可能自带主体。
                    # 原来只放行**纯数字**，于是规格表的 `915 克` / `45 分钟[4]`
                    # 全部落成（未指明）—— 第三批留出集的主体得分就卡在这里
                    # （manual_drone_spec 14 条未指明，全是这种值行）。
                    # 主体用上文标签：`裸机重量（带桨叶）` 换行 `915 克`。
                    lbl = ctx_of.get(sent, "")
                    if lbl:
                        subj, stype = lbl, _subject_type(lbl, vocab)
                        stype = "其他" if stype == "other" else stype
                # 有方向的数值用变动口径（涨跌幅/变动量），不能沿用水平口径（占比(%)）
                metric = change_metric(unit) if dsign else _pick_metric(left, right, unit)
                ym = _MONTH_RE.search(sent)
                y = _YEAR_FULL.search(sent)
                period = ""
                if ym:
                    period = f"{ym.group(1)}-{int(ym.group(2)):02d}"
                elif y:
                    period = y.group(1)
                cands.append({
                    "sent": sent, "raw": raw,        # 供 LLM 归位定位
                    "src": "规则",
                    "subj": subj, "stype": stype,
                    "metric": metric,
                    "value": val, "unit": unit, "dir": dsign,
                    "period": period, "chapter": chapter[:20],
                })
                prev_end, prev_subj, prev_stype = end, subj, stype

    # 第二趟 A（可选）：模型**直接抽取**事实。
    #
    # 与下一趟的"归位"不是一回事：归位只回答"这个数在说谁"，救不了"数值压根没抽出来"
    # —— `4～6℃`（℃ 不在单位表）、`下降1.8%`（负值被丢）、`10～18毫米`（区间只抽到右端）。
    # 这条通道让模型自己决定"哪些是可计量事实"，把"什么算单位/区间/序数/坐标"
    # 这些语义判断从词表里解放出来。输出全部过本地字面校验（见 llm_extract._verify），
    # 模型编的数字进不来。
    #
    # 合并策略：**规则抽到的用规则数值（位置精确、可复现），主体取模型的**（实测更准）；
    # 规则没有的才新增。这样规则一条不退化，模型只贡献增量。
    extract_added = 0
    audit = getattr(cfg, "llm_audit", None) if cfg is not None else None
    if cfg is not None and getattr(cfg.llm, "extract_ready", False) and sents:
        try:
            from ..analyzers.llm_extract import extract_facts

            # 只送"规则一条都没抽到"的句子（可用 extract_only_empty 关掉）。
            # 规则抽到事实的句子，抽取通道多数只是重复抽一遍；真正的增量在
            # 规则颗粒无收的句子（表格竖排、`4～6℃`、`下降1.8%`）。
            # 全句送检实测 8102 字的文档要 2 分钟以上，只送空句后请求数降一个量级。
            sent_has: dict[str, int] = {}
            for c in cands:
                sent_has[c["sent"]] = sent_has.get(c["sent"], 0) + 1
            only_empty = bool(getattr(cfg.llm, "extract_only_empty", True))
            # 体裁路由：规则覆盖度过低时不再"只补空句"，整份交给模型。
            # 开关默认关；打开后对"数字很多但规则抽不出"的陌生版式生效。
            if only_empty and getattr(cfg.llm, "extract_auto", False):
                doc_text = model.text()
                if _should_route_llm(len(doc_text), len(cands),
                                     len(NUM_RE.findall(doc_text))):
                    only_empty = False
                    if audit is not None:
                        audit["route"] = "llm_full"
            targets = [s for _, s in sents if not only_empty or not sent_has.get(s)]
            facts = extract_facts(targets, cfg, audit,
                                  contexts=ctx_of if getattr(
                                      cfg.llm, "extract_context", True) else None)
            chapter_of = {s: ch for ch, s in sents}
            rule_idx: dict[tuple[str, float], list[dict]] = {}
            for c in cands:
                # 索引必须用**绝对值**：规则侧现在会把 `下降1.8%` 存成 -1.8，
                # 而模型返回的 value 永远照原文写正数（prompt 里就是这么要求的）。
                # 用带符号的值建索引，这些事实会被判成"规则没抽到"而重复新增一条。
                rule_idx.setdefault((c["sent"], round(abs(c["value"]), 6)), []).append(c)
            for f in facts:
                bucket = rule_idx.get((f["sent"], round(abs(f["value"]), 6)))
                if bucket:
                    c = bucket.pop(0)          # 同一句同值出现多次时逐条消费
                    if f["subject"]:
                        # 规则主体带型号、模型给的是泛称时**保留规则的**。
                        # 实测 `声谷 A3 …续航 6.5 小时` 模型给「续航」，
                        # 规则给「声谷A3」—— 型号是区分性信息，不能被泛称覆盖。
                        keep_rule = bool(_MODEL_NO.search(c["subj"])) \
                            and not _MODEL_NO.search(f["subject"])
                        if not keep_rule:
                            c["subj"] = f["subject"]
                            c["src"] = "大模型"
                            t = _subject_type(f["subject"], vocab)
                            c["stype"] = "其他" if t == "other" else t
                    # 方向**不采纳模型给的**：规则那侧的符号是从可复核的左窗口推出来的，
                    # 模型给的是自由文本标签。两者冲突时以本地为准（忠实性纪律）。
                    continue
                if len(cands) >= _MAX_TRIPLES:
                    break
                subj = f["subject"]
                t = _subject_type(subj, vocab) if subj else "other"
                # 模型补出来的事实同样要带符号，否则和规则抽到的同类事实
                # 一个正一个负，同一列里求均值就是错的。
                dsign = sign_of_label(f["direction"])
                if not dsign:
                    pos = f["sent"].find(str(f["raw"]))
                    if pos >= 0:
                        dsign = sign_at(f["sent"], pos) or sign_of(
                            _left_clause(f["sent"], pos))
                v = f["value"] * (-1 if dsign < 0 else 1)
                cands.append({
                    "sent": f["sent"], "raw": f["raw"], "src": "大模型",
                    "subj": subj, "stype": "其他" if t == "other" else t,
                    "metric": (change_metric(f["unit"]) if dsign
                               else _UNIT_METRIC.get(f["unit"], "")),
                    "value": v, "unit": f["unit"], "dir": dsign,
                    "period": _period_of(f["sent"]),
                    "chapter": chapter_of.get(f["sent"], "")[:20],
                })
                extract_added += 1
        except Exception as exc:
            # **不许静默失败**。抽取通道是"普适性"的主路径，它挂了必须能被看见：
            # 之前写成 `except Exception: extract_added = 0`，
            # 于是"模型一次都没调"和"调了但没新增"在结果里长得一模一样，
            # 排查时只能靠猜。异常写进 audit，报告与网页都会显示。
            extract_added = 0
            if audit is not None:
                audit["extract_error"] = f"{type(exc).__name__}: {exc}"[:240]

    # 第二趟（可选）：只把"这个数在说谁"换成大模型，数值定位仍走规则。
    # 失败或未配置时静默保留规则结果。
    #
    # 按需开关（auto）：先用一次小批量请求"探"一下，再决定要不要全量归位。
    #
    # 为什么不用"规则主体缺失率"当闸门：那个数字会被去重压扁（统计公报去重前 54%、
    # 去重后只剩 10%），而且规则抓出来的"加值""校生"这种截断碎片会被算成"抓到了"。
    # 抽样探测直接比较"规则给的主体 vs 大模型给的主体"一不一致，不依赖任何
    # 关于文体的先验假设，也不受去重影响。
    used_llm = 0
    used_abstain = 0
    probe_note = ""
    auto_on = True
    # 审计计数器由调用方（Web 层）挂在 cfg 上，用来向用户交代"到底调没调模型"
    # （第二趟 A 已经取过一次，这里复用同一个 dict，不重复定义）
    if cfg is not None and getattr(cfg.llm, "subject_auto", False) and cands:
        from ..analyzers.llm_subject import resolve_subjects as _resolve

        n = min(int(getattr(cfg.llm, "subject_probe_slots", 24) or 24), len(cands))
        try:
            probe = _resolve([(c["sent"], c["raw"]) for c in cands[:n]], cfg)
            agree = _subject_agreement([c["subj"] for c in cands[:n]], probe)
            thr = float(getattr(cfg.llm, "subject_auto_threshold", 0.6) or 0.6)
            auto_on = agree < thr
            probe_note = (f"；按需探测：抽样 {n} 个数值，规则与大模型主体一致率 "
                          f"{agree*100:.0f}%（阈值 {thr*100:.0f}%）")
            probe_note += "，低于阈值 → 全量归位" if auto_on else "，达到阈值 → 判定规则已够用，跳过全量归位"
        except Exception:
            auto_on = True          # 探测失败就按"需要增强"处理，不静默降级掉质量

    if cfg is not None and getattr(cfg.llm, "subject_ready", False) and auto_on and cands:
        try:
            from ..analyzers.llm_subject import resolve_subjects

            # 只归位"规则抽到的"候选：抽取通道新增的那些已经自带主体，
            # 再问一遍纯属重复付费（同一句话会被问两次）。
            rule_only = [c for c in cands if c["src"] == "规则"]
            subs = resolve_subjects([(c["sent"], c["raw"]) for c in rule_only], cfg, audit)
            for c, s in zip(rule_only, subs):
                # 三种语义必须分开处理（早期版本把它们压成一种，代价很大）：
                #   None → 模型没作答        → 保留规则结果
                #   ""   → 模型说"没有对象"   → 规则主体若是碎片就清空，否则兜底保留
                #   非空 → 采纳
                # 为什么弃权不无条件清空：模型弃权本身也会错（"国补的补贴标准"这种
                # 它答不上来但规则是对的），无条件清空等于把对的结果也扔掉。
                # 为什么也不能无条件保留：规则主体常是半句话（"震已造成"）。
                if s is None:
                    continue
                if s == "":
                    if not _looks_fragment(c["subj"]):
                        c["src"] = "规则（模型弃权）"
                        continue
                    c["subj"] = ""
                    c["src"] = "大模型判无主体"
                    c["stype"] = "其他"
                    used_abstain += 1
                    continue
                c["subj"] = s
                c["src"] = "大模型"
                t = _subject_type(s, vocab)
                c["stype"] = "其他" if t == "other" else t
                used_llm += 1
            # 审计里的"弃权"要按**真正清空**的条数报，而不是模型说"未指明"的条数——
            # 中间还有一道碎片闸门会把一部分兜底回规则结果。
            if audit is not None:
                audit["abstained"] = used_abstain
        except Exception:
            used_llm = 0
            used_abstain = 0

    # 第三趟：去重 + 成行
    rows: list[dict] = []
    seen: Counter[str] = Counter()
    for c in cands:
        # 主体抽不出也不丢记录：数值本身是真的
        subj = _strip_footnote(c["subj"]) or "（未指明）"
        stype = c["stype"] or "其他"
        # 方向必须进去重键：`食品价格下降1.8%` 与 `食品价格上涨1.8%` 是两条不同的事实，
        # 而它们的指标口径现在统一叫「涨跌幅(%)」。不带符号去重会把两者判成同一条重复，
        # 白丢一半记录（本文件的去重上限是"同一事实留 3 条"，撞上了就静默丢）。
        d = int(c.get("dir") or 0)
        # 数值也必须进去重键。键里只有「主体|指标|时期|方向」时，同一个标签下的
        # 不同数值会被判成"同一事实重复出现"：规格表里 `尺寸` 标签下的长/宽/高
        # 都是「长度(毫米)」，撞上"同一事实留 3 条"就静默丢 —— 实测给值行补上
        # 标签主体后，无人机规格那份从 145 行掉到 130 行、白丢 2 条 gold。
        # 不同数值本来就**不是**同一条事实，这个上限只该管"同一数值被反复提到"。
        key = (f"{subj}|{c['metric']}|{c['period']}|{'+' if d >= 0 else '-'}"
               f"|{round(float(c['value']), 2)}")
        if subj == "（未指明）":
            # 主体未指明时，不同句子里的数值会挤进同一个键，被"同一事实只留 3 条"
            # 批量误杀（实测留出集抽取数 156 → 120、召回 0.86 → 0.83）。
            # 这类记录本来就没有"同一事实"可言，用原句指纹区分才合理。
            key = f"{key}|{c['sent'][:40]}"
        seen[key] += 1
        if seen[key] > 3:                # 同一事实重复出现只保留前几条
            continue
        rows.append({
            "主体": subj,
            "主体类型": stype,
            "指标": c["metric"],
            "数值": c["value"],
            "单位": _UNIT_METRIC.get(c["unit"], ""),
            "时期": c["period"],
            "章节": c["chapter"],
            "主体来源": c["src"],
            "原句": c["sent"][:160],
        })
    # 主体列里混进了指标词：「比上年同期提高0.9个百分点」会被切成主体"期提高"，
    # 而"增长/下降/占比(%)"这类值本来就属于「指标」列。
    # 判据是结构性的、不含任何词表：**同一个值同时出现在指标列里，它就不是主体。**
    # 不修的话，"各主体的排名/构成"里会出现「下降（3 条）」这种压根不是主体的类目。
    metric_vals = {str(c.get("metric", "")).strip() for c in cands} - {""}
    if metric_vals:
        for r in rows:
            s = str(r.get("主体", "")).strip()
            if s and s in metric_vals:
                r["主体"] = "（未指明）"
                r["主体类型"] = "other"

    note = f"从叙述句中抽出 {len(rows)} 条可计量事实"
    if extract_added:
        note += f"，其中 {extract_added} 条是规则没抽到、由大模型补出的"
    if used_llm:
        note += f"，其中 {used_llm} 条的主体由大模型归位"
    if used_abstain:
        note += f"，{used_abstain} 条经大模型判定确实没有主体"
    if probe_note:
        note += probe_note
    rs = RecordSet(
        name="正文事实（主体 × 指标 × 数值）",
        source="triples",
        columns=["主体", "主体类型", "指标", "数值", "单位", "时期", "章节",
                 "主体来源", "原句"],
        rows=rows,
        note=note,
        # 这两列不参与任何分组统计：主体来源只说明"这条是谁判的"，
        # 拿它分组等于在描述工具自身；原句每条都不同，是标识列不是维度。
        group_exclude=["主体来源", "原句"],
    )
    _profile(rs)
    return rs


def _from_pipe_text(model: DocumentModel) -> list[RecordSet]:
    """从"竖线对齐"的纯文本重建表格。

    PDF 里的表格常常没有框线，PyMuPDF 的 find_tables 认不出来；
    但只要每行还留着 `|` 分隔符，就能还原成记录矩阵。
    注意 PDF 提取会把连续行拼成一段，所以要在每个 `|` 前重新断开。

    只对**正文段落**做竖线还原：Markdown / Word 里已经结构化的表格
    （`kind == "table"`）由 `_from_tables` 负责，这里若再解析一遍，
    会产出一批没有表头的"文本表格 N"（列被默认命名成 列1/列2…），
    既与前者重复，又会因列名失真产生"列2分布"之类伪结论。
    """
    raw_rows: list[list[str]] = []
    for p in model.paragraphs:
        if p.kind == "heading" or p.kind == "table":
            continue
        # 行边界：换行，或 PDF 换行丢失后留下的连续竖线（"| 末列 | | 下一行 |"）
        for line in re.split(r"\n+|\|(?:\s*\|)+", p.text):
            if line.count("|") < 2:
                continue
            cells = [_clean_cell(c) for c in line.strip().strip("|").split("|")]
            if cells and all(re.fullmatch(r":?-{2,}:?", c or "") for c in cells):
                continue                      # Markdown 的 |---|---| 分隔行
            raw_rows.append(cells)

    tables: list[list[list[str]]] = []
    cur: list[list[str]] = []
    for r in raw_rows:
        if cur and len(r) == len(cur[0]):
            cur.append(r)
        else:
            if len(cur) >= 3:
                tables.append(cur)
            cur = [r]
    if len(cur) >= 3:
        tables.append(cur)

    out: list[RecordSet] = []
    for i, rows in enumerate(tables):
        header = rows[0] if _looks_header(rows[0]) else [f"列{j+1}" for j in range(len(rows[0]))]
        body = rows[1:] if _looks_header(rows[0]) else rows
        width = len(header)
        recs = []
        for r in body:
            if len(r) < width:
                r = r + [""] * (width - len(r))
            rec = {header[j]: _norm_value(r[j]) for j in range(width)}
            if any(v for v in rec.values()):
                recs.append(rec)
        if len(recs) < 2:
            continue
        rs = RecordSet(
            name=f"表格 {i+1}：{ ' / '.join(header[:4]) }" if _looks_header(rows[0]) else f"文本表格 {i+1}",
            source="table",
            columns=[h or f"列{j+1}" for j, h in enumerate(header)],
            rows=recs,
            note=f"由竖线对齐文本还原，共 {len(recs)} 条记录、{width} 个字段",
        )
        _profile(rs)
        out.append(rs)
    return out


# ---------------------------------------------------------------- 通道 B：条目化清单

def _from_list_items(model: DocumentModel, vocab: dict[str, str]) -> RecordSet | None:
    rows: list[dict] = []
    for p in model.paragraphs:
        if p.kind != "list":
            continue
        for line in p.text.split("\n"):
            m = _LIST_ITEM.match(line)
            if not m:
                continue
            body = m.group(1).strip()
            nm = _NUM_RE.search(body)
            if not nm:
                continue
            val, unit = parse_num(nm)
            if val is None:
                continue
            left = body[: nm.start()]
            subj, stype = _pick_subject(left, vocab)
            if not subj:
                continue
            rows.append({
                "主体": subj,
                "主体类型": stype,
                "指标": _pick_metric(left, body[nm.end(): nm.end() + 8], unit),
                "数值": val,
                "单位": _UNIT_METRIC.get(unit, ""),
                "章节": "清单条目",
            })
    if len(rows) < 3:
        return None
    rs = RecordSet(
        name="清单条目（逐条计量）",
        source="list",
        columns=["主体", "主体类型", "指标", "数值", "单位", "章节"],
        rows=rows,
        note=f"从 {len(rows)} 个条目中解析出主体与数值",
    )
    _profile(rs)
    return rs


# ---------------------------------------------------------------- 维度画像

def _profile(rs: RecordSet) -> None:
    """判断每一列的数据形态，决定它能支撑哪类分析视角。"""
    for col in rs.columns:
        vals = [r.get(col, "") for r in rs.rows]
        nonempty = [v for v in vals if str(v).strip() != ""]
        if not nonempty:
            rs.types[col] = "empty"
            continue
        numeric = sum(1 for v in nonempty if looks_numeric(v))
        time_like = sum(1 for v in nonempty if _YEAR_RE.fullmatch(str(v).strip())
                        or re.match(r"^(19|20)\d{2}[-/年]", str(v).strip()))
        n = len(nonempty)
        uniq = len(set(map(str, nonempty)))
        name_hint = bool(re.search(r"时期|时间|年份|年度|日期|月份|date|year|month", col, re.I))
        if re.fullmatch(r"(序号|编号|行号|No\.?|no|id|ID|#)", col.strip()):
            rs.types[col] = "id"              # 行号不是度量，不能参与求和/均值
        elif time_like / n >= 0.5 and uniq >= 2 and (name_hint or time_like / n >= 0.8):
            rs.types[col] = "time"
        # 注意：不要把「等级」放进这里 —— 它既可能是分桶标签，
        # 也可能是带方向的序数刻度值（如 -3…+3 的评价等级），那种必须当数值列
        elif re.search(r"进度|阶段|次序|序位|档位", col) and 3 <= uniq <= 20:
            # 有序分桶：不是类别（不该出构成图），但可以当"轴"看变化
            rs.types[col] = "ordinal"
        elif numeric / n >= 0.7:
            rs.types[col] = "numeric"
        elif uniq / n >= 0.95 and n >= 8:
            rs.types[col] = "id"          # 几乎每行都不同，是标识不是维度
        else:
            rs.types[col] = "category"


def build_recordsets(model: DocumentModel, ents: dict, ctx: dict | None = None,
                     cfg: "Config | None" = None) -> list[RecordSet]:
    """汇总各通道产出的记录集，按信息量排序。

    前三条通道（表格 / 竖线文本 / 清单）依赖原文里"已经成形"的结构；
    通道 D 不依赖任何结构，直接把句子当记录、把 NLP 标注当维度，
    因此纯叙述型文档也能重建出可用宽表。
    """
    vocab = _build_vocab(ents)
    sets: list[RecordSet] = []
    sets.extend(_from_tables(model))
    seen_tables = {(rs.name, len(rs.rows)) for rs in sets}

    # **正文本身就是表格拼出来的文档（Excel），跳过全部正文通道。**
    # 表格已经把每个数挂在正确的列名下；正文通道再读一遍只会得到
    # `主体=营业收入 / 指标=占比(%) / 数值=61.5` 这种**列名全错**的重复事实
    # —— 而 61.5% 其实是"占比"列、0.8% 才是"同比增减"列，两个数被并进同一个
    # 指标名下。数都是原文里的数，指标名却错了，比漏抽更隐蔽。
    # 判据是结构（正文是否由表格生成），不是文件扩展名。
    if (model.meta or {}).get("text_from_tables"):
        return sets

    for rs in _from_pipe_text(model):
        key = (rs.name, len(rs.rows))
        if key not in seen_tables:
            sets.append(rs)
            seen_tables.add(key)
    li = _from_list_items(model, vocab)
    if li:
        sets.append(li)
    tri = _from_sentences(model, vocab, cfg)
    if len(tri.rows) >= 3:
        sets.append(tri)

    ctx = dict(ctx or {})
    ctx.setdefault("entities", ents)
    try:                                   # 延迟导入，避免与 textrecords 互相引用
        from .textrecords import build_text_recordsets
        sets.extend(build_text_recordsets(model, ctx))
    except Exception:
        pass

    sets.sort(key=lambda s: (-len(s.rows) * (len([c for c in s.columns if s.types.get(c) == 'category'])), ))
    return sets
