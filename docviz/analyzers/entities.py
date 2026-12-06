"""关键实体抽取：词性标注 + 正则规则（人名 / 机构 / 地名 / 时间 / 金额）。"""

from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache

from ..config import Config
from ..models import DocumentModel
from ..nlp.tokenizer import dict_tag, is_stopword, posseg_cut, read_data_file
from ..nlp.units import NUM_RE

_ORG_SUFFIX = (
    "大学|学院|研究院|研究所|科学院|学会|协会|基金会|委员会|中心|集团|公司|银行|"
    "基金|企业|工厂|医院|出版社|实验室|研究院所|总局|管理局|监管局|部门|政府|"
    "教育部|科技部|财政部|发改委|国资委|证监会|银保监会|人民银行|"
    "组织|机构|博物馆|图书馆|美术馆|事务所|总署|公署|分署|厅|局|委|办|站|馆|社|院|部"
)
# 「院」「部」两个单字是为了 `中国工程院`/`住房城乡建设部` 这类不写全称的机构。
# `该院`/`干部`/`内部` 只有 2 字，会被 _clean_org 的 len<3 挡掉。
# 说明：末尾单列一个「院」是为了 `中国工程院`、`国务院`、`法院`、`设计院` 这类
# 不带"学院/研究院/医院"完整词的机构。`该院`/`全院` 只有 2 字，会被 _clean_org 的
# len<3 挡掉，不会污染。
# 词性标注会把"这里成为统辖西域的军政中心"整句标成机构名（因为含"中心"），
# 靠这些代词/动词把它挡掉。"高校"是通称不是机构名（"部分高校""年高校"是切词残渣）
_ORG_BLOCK = ("这里", "那里", "成为", "因此", "我们", "他们", "以及", "由于",
              "通过", "进行", "开展", "包括", "例如", "其中", "这个", "那个", "一个",
              "高校", "该校", "全校", "我校", "高校的")
# 前缀上限 12→16：中文机构全称常超 14 字（"宁德时代新能源科技股份有限公司"15 字），
# 12 字上限会把首字截掉（"德时代…"）。上限放到 16 后仍由 _clean_org 过滤片段。
_ORG_RE = re.compile(rf"[\u4e00-\u9fa5A-Za-z0-9]{{2,16}}(?:{_ORG_SUFFIX})")
_TIME_RES = [
    re.compile(r"(?:19|20)\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日"),
    re.compile(r"(?:19|20)\d{2}\s*年\s*\d{1,2}\s*月"),
    # 任意纪年（含"公元前111年""前111年""366年"），历史类文档否则全漏
    re.compile(r"(?:公元前|前)?\s*\d{1,4}\s*年"),
    re.compile(r"[\u4e00-\u9fa5]{1,4}[一二三四五六七八九十]{1,4}\s*年"),   # 元鼎六年、隆安四年
    re.compile(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}"),
    re.compile(r"\d{1,2}\s*月\s*\d{1,2}\s*日"),
    re.compile(r"[一二三四]季度|上半年|下半年|一季度|二季度|三季度|四季度"),
    re.compile(r"[一二三四五六七八九十百]+世纪|(?:20|21)世纪"),
]
_AMOUNT_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:万亿元|千亿元|百亿元|亿元|万元|亿美元|万美元|美元|元|人民币|%|％|个百分点)"
)
_TITLE_WORDS = "教授|院士|博士|主任|院长|校长|经理|总裁|董事长|秘书长|研究员|工程师|书记|局长|部长"
_PERSON_RE = re.compile(rf"[\u4e00-\u9fa5]{{2,4}}(?={_TITLE_WORDS})")
_SPEECH_RE = re.compile(r"[\u4e00-\u9fa5]{2,4}(?=表示|指出|认为|强调|介绍|说道|提到)")
_SAMPLE_LIMIT = 400_000
# 人名尾字黑名单：这些字结尾的基本不是人名，用于压掉 jieba 词性误判
_BAD_TAIL = set(
    "平式型化性度率量额数年月份日周季省市县区国学会部局院所司组队类项个种面点线上下中里外"
    "的了一是在和与及或者也就都而其为以对从到把被让给使由该此各每某等者所且则若如并但"
    "郡国州府道朝代世期通"
    # 常用名词尾字：`柳树`/`沙滩`/`索引`/`养老`/`申请人`/`严格执行`/`车间`/`管理层`
    # 全是"单字姓氏 + 常用名词"被 jieba 标成 nr 的假人名。
    # 这些人名尾字在真实姓名里极罕见，加进来不会误伤（金标里的 20 个人名一个都不沾）。
    "树滩老引人行层间风"
)
_ORG_HINT = (
    "大学", "学院", "学校", "研究", "科学院", "委员会", "中心", "集团", "公司", "银行",
    "基金", "企业", "工厂", "医院", "出版社", "实验室", "协会", "学会", "政府"
)
_PLACE_SUFFIX = ("省", "市", "自治区", "特区", "县", "区", "州", "地区", "半岛", "流域", "群岛", "国",
                 "走廊", "高原", "平原", "盆地", "沙漠", "草原", "山脉", "半岛", "岛屿",
                 "山", "江", "河", "湖", "海", "关", "窟", "沟", "谷", "港", "湾",
                 "寺", "庙", "塔", "陵", "园", "镇", "村", "城", "郡", "道", "路")
# 2 字地名只认这些**强地名后缀**：`阳关`/`沙县`/`瓜州` 是地名，
# 而 `城市`/`外国`/`三省`/`五省`/`蓝海`/`重镇` 是普通名词或伪地名
# （它们的后缀 市/国/省/海/镇 都太泛，不能单独作判据）。
_PLACE_STRONG_TAIL = set("关州县山河湖泉窟陵寺塔园域")
# 景点名常被标成 nz 而不是 ns（`月牙泉`）。只认实体景观后缀，且长度 ≥3。
_PLACE_NZ_TAIL = set("山湖泉窟关陵寺塔园")

# 地理通名：`长三角/ns` + `地区/n` 要并成一条。这是**封闭类**（地形/区划通名）。
_GEO_GENERIC = ("地区", "流域", "平原", "盆地", "高原", "走廊", "群岛", "半岛",
                "山脉", "沙漠", "草原")
# 以数词开头的"伪地名"（`五省`、`三省`）不是完整地名，可以和前面的方位词合并。
_GEO_NUM_HEAD = set("一二三四五六七八九十百千万几数")

_ORG_SUFFIX_TAIL = tuple(_ORG_SUFFIX.split("|"))
# 朝代、政权、民族名常被词性标注误判为人名（"乌孙""秦汉""元鼎"）
_NON_PERSON = {
    "秦汉", "汉朝", "东汉", "西汉", "新莽", "东晋", "西晋", "北周", "北魏", "前秦",
    "后秦", "前凉", "后凉", "西凉", "北凉", "南凉", "隋唐", "唐朝", "隋朝", "战国",
    "春秋", "月氏", "大月氏", "乌孙", "匈奴", "北匈奴", "突厥", "吐谷浑", "吐蕃",
    "羌人", "氐族", "鲜卑", "柔然", "回鹘", "党项", "契丹", "女真", "蒙古", "满洲",
    "归义军", "安史",
}
# ---------------------------------------------------------------- 人名过滤
# jieba 会把**谓语短语**标成 nr：`查明`/`高达`/`东渐`/`明显改善`。
# 而它们的首字往往恰好是罕见姓氏（查/高/东/明），"首字是姓氏"这条判据完全挡不住。
# 三类封闭集合都是**语言学封闭类**（动词、程度副词、职务词），不是领域词表：
#   ① 动词：`查明害虫天敌`、`佛教东渐`、`年蒸发量高达2486毫米`
#   ② 程度/频率副词开头：`稳定性明显改善`
#   ③ 职务/序数词：`担任首任主任` 被 `_PERSON_RE` 截成「任首任」
_NAME_VERB = {
    "查明", "高达", "增至", "达到", "超过", "突破", "增长", "下降", "提高", "降低",
    "完成", "实现", "累计", "共计", "合计", "覆盖", "服务", "生产", "销售", "进口",
    "出口", "投入", "支出", "新增", "回落", "上升", "减少", "增加", "取得", "贡献",
    "产生", "拥有", "录得", "东渐", "西渐", "南传", "北传", "改善", "提升", "优化",
    "加强", "推进", "推动", "促进", "支持", "保障", "落实", "开展", "实施", "发展",
    "改革", "创新", "建设", "扩大", "缩小", "持平", "上涨", "下跌", "显示", "表明",
    # 言说/发布类：`教育部科学技术司公布` 会被并成「司公布」，尾两字正是动词
    "公布", "发布", "表示", "指出", "介绍", "强调", "报道", "透露", "通报", "宣称",
}
_NAME_BAD_HEAD = (
    "明显", "显著", "大幅", "小幅", "略有", "略微", "持续", "不断", "进一步",
    "基本", "全面", "有效", "逐步", "稳步", "同比", "环比", "分别", "共同", "初步",
    "均", "都", "也", "还", "已", "正", "将", "未", "不", "很", "极", "较", "更", "最",
)
_NON_NAME_WORDS = {
    "首任", "现任", "前任", "历任", "院长", "主任", "局长", "部长", "书记",
    "经理", "总裁", "董事长", "教授", "院士", "博士", "先生", "女士", "老师",
    "同志", "领导", "专家", "学者", "作者", "记者", "编辑", "医生", "律师",
    "工程师", "研究员", "主席", "总理", "省长", "市长", "县长", "校长", "委员",
}
# 合名时名字部分的禁区：功能词、方位、时间、量词。命中即不合并。
_GIVEN_BAD = set("的了是在和与及或等中上下里外内前后年月日个名位家所把被让给使由对从到为以于之其")
# 3 字 nr 词尾若是这些动词/方位字，说明 jieba 把后面的字并进来了：
# `张骞通西域` → `张骞通/nr`、`玄奘西行` → `玄奘西/nr`。
_NAME_TRAIL = "通西东行"

# 正则容易把前置介词一起吞进来，例如"根据教育部"
_ORG_TRIM = (
    "根据", "按照", "依托", "联合", "会同", "来自", "包括", "例如", "其中", "以及",
    "由", "在", "与", "和", "从", "对", "为", "如", "向", "至", "的", "了",
    "加大对", "这一变化反映出", "反映出", "这些", "部分", "全省", "全国", "本年",
    "该", "本", "各", "某", "多家", "多家", "一批",
    # 扩展：切除前置功能词/动词，避免把整句吞进机构名
    "是我", "我国", "我们", "他们", "她们", "它们", "此次", "因此",
    "是", "作为", "通过", "进行", "开展", "导致", "使", "让", "令", "将", "把", "被",
    "调任", "设立", "共建", "建立", "参与", "鼓励", "低于", "经", "制约", "成为",
    "组建", "成立", "协同", "推动", "促进", "支持", "资助", "牵头", "负责", "检查",
    "计划", "新增", "尚无", "固定", "偷工减料", "获得", "取得",
    # 报道类前缀："据彭博社/据新华社" → "彭博社/新华社"
    "据", "据悉", "报道称", "援引",
    # 财务/法律短语前缀："归属于母公司股东的净利润" → "母公司"（随后被泛称表挡掉）。
    # 不加它，整段"归属于母公司"会被当成一个机构名。
    "归属于", "计入", "合并", "对比", "同比", "环比",
)
# 切除后若仍含这些动词，说明整句被吞（非机构名），直接丢弃。
# 注意：**不要**加"建设"——"中国建设银行"这类真机构名会含"建设"被误杀。
_ORG_CLAUSE_VERB = (
    "调任", "设立", "共建", "建立", "参与", "鼓励", "制约", "成为", "开展", "导致",
    "推动", "促进", "资助", "牵头", "检查", "计划", "新增", "尚无", "偷工减料",
    "获得", "取得", "任首", "评选", "签署", "收购", "注资",
)
# 并列连接符：`市住建局会同市发改委、市财政局`、`清华大学与浙江大学` 会被正则
# 整段吞成一条"机构"，结果两个真机构都漏抽、还多出一条假机构。
# 切 `会同 / 以及 / 与 / 及`；**不切 `和` 与 `暨`**——
# `和记黄埔`、`暨南大学` 会被切坏（两条对照组都在夹具里）。
_ORG_SPLIT_RE = re.compile(r"以及|会同|与|及")

# 机构名左侧误吞的**人名/动词**：`陈守拙从浙江农业大学`、`同年当选为中国昆虫学会`、
# `万元捐赠给浙江农业大学`。判据是介词/动词位置，不是词表 ——
# 切在最后一个「从/给/为」之后，且剩下的部分要够长（≥4 字）才动刀。
# **只切这三个字**：`对` 会误伤「对外经济贸易大学」，`向` 会误伤「向阳区…」。
_ORG_LEFT_CUT = re.compile(
    r".*(?:[从给为]|当选|担任|聘任|出任|任职|被送往|送往|送至|前往|来到|位于|设在|地处)")

# 泛称：行政/组织类的**普通名词**，本身不是具名机构。
# 判据是"能不能被唯一指认"——`市政府` 指哪个市？`直属机构` 是哪些？`母公司` 是谁？
# 这类词进实体排名只制造噪声。**精确匹配**，绝不做子串匹配
# （否则"公司"会把"星辰科技公司"一起挡掉）。
_ORG_GENERIC = {
    "政府", "人民政府",
    "区政府", "市政府", "县政府", "镇政府", "省政府", "乡政府",
    "区人民政府", "市人民政府", "县人民政府", "镇人民政府", "省人民政府", "乡人民政府",
    "部门", "各部门", "市政府各部门", "政府各部门", "直属机构", "机构", "单位",
    "母公司", "子公司", "分公司", "总公司", "公司", "集团", "企业",
    # 「上市公司 / 股份公司 / 有限公司」是**类别名**，不是具名机构 ——
    # 和「人民政府」同类。财报 PDF 里 `归属于上市公司股东` 会让它反复命中，
    # 而且一旦进了实体词典，`_pick_subject` 的「实体优先」就会把
    # `所有者权益`、`净利润` 全部夺成「上市公司」。
    "上市公司", "股份公司", "有限公司", "股份",
    "监测站", "乡镇监测站",
}

# `成为五凉文化中心` 是"成为…的中心"这种**描述**，不是机构名。
# 判据是句法位置：系词/变化动词紧贴前置 + 功能性地名后缀。
# **不能一律挡"中心"**——`产品研发中心` 是真机构（而且当前还漏抽）。
_ORG_DESCRIPTIVE_TAIL = ("中心", "基地", "枢纽", "门户", "窗口")
_ORG_COPULA = re.compile(r"(?:成为|是|作为|建成|打造|形成|堪称|被誉为)\s*$")

# 省级行政区是封闭集合，直接按名单匹配即可 ——
# 否则"青海、宁夏、西藏"这类不带省/市后缀的地名会整片漏掉
# 正则通道的**专名性闸门**：具名机构必须以行政区划/国家前缀开头。
# `_ORG_RE` 从任意位置起匹配 2–16 字，统计公报里于是把
# `规模以下工业企业和服务业企业`、`教育部门统计范围内的三级甲等医院`
# 这类**描述性类别**整段吞成机构名（实测一份公报 20 条预测里 18 条是垃圾）。
# 词性通道（nt）没有这个问题，所以只在正则通道加这道闸。
# 前缀是封闭类：国家/中央机构 + 单字行政区划 + 拉丁字母（外文机构名）；
# 具体地名不写词表 —— 用文档自身的 ns 词动态判断（`敦煌研究院` 靠 `敦煌/ns` 通过）。
_ORG_ADMIN_HEAD = ("中国", "中华", "中央", "国家", "全国", "联合国", "国务院",
                   "省", "市", "区", "县", "州", "乡", "镇", "村", "街")
# 例外一：以强机构后缀收尾的，即使没有地名前缀也算具名机构
# （`复旦大学`/`清华大学`/`农业虫害鼠害综合治理研究国家重点实验室`）。
# 注意**不含** 医院/学校/机构 —— `附属医院`/`高等学校`/`技术开发机构`
# 正是统计公报里被误当机构名的描述性类别。
_ORG_STRONG_TAIL = ("大学", "学院", "科学院", "研究院", "研究所", "实验室",
                    "公司", "集团", "中心", "医院", "部")
# 例外二：名称里含这些词的是全国性机构（`农业…国家重点实验室` 的「国家」在中间）。
_ORG_NATIONAL = ("国家", "中国", "中华", "全国", "中央", "联合国")
# 例外三：部委名本身就是专名，但首字不是地名（`教育部`/`科技部`）。
_ORG_KNOWN_HEAD = ("教育部", "科技部", "财政部", "发改委", "国资委", "证监会",
                   "银保监会", "人民银行", "国务院", "工信部", "商务部", "农业部",
                   "卫生部", "住建部", "交通部", "水利部", "公安部", "外交部")
# **描述性标记**：出现任意一个就说明这是"类别描述"而不是具名机构。
# 统计公报里 20 条假机构全部命中其中之一（或命中下面的"坏首字"）。
_ORG_JUNK = ("的", "和", "及", "或", "以上", "以下", "范围", "其他", "附属",
             "相关", "规模", "全部", "各类", "各级", "非企业",
             # 语篇/量化标记：`二是部分企业集团`、`专项调查对企业集团`
             "部分", "一是", "二是", "三是", "四是", "专项",
             # 「等」是列举收尾标记，机构名里几乎不会出现。
             # `关联交易公允金额调整等事项经公司` 靠这一条 + 长度上限挡住 ——
             # 它的 head「关联」被 jieba 误标成 ns，词性判据在这里失效。
             "等")
_ORG_LEVEL = re.compile(r"[一二三四五六七八九十]级")
# 以这些字开头的一律不是机构名（`类企业`/`分产业部门`/`占全部…`）。
_ORG_BAD_HEAD = set("类分占各该本全但此而并且则回")
# 以这些词开头的不是具名机构（`专项调查…`、`部分企业集团`、`各级…`）。
_ORG_BAD_PREFIX = ("专项", "部分", "有关", "各级", "全部", "规模")

# 人造组织的宽泛后缀：任何谓语都能拼上去（`实现归属于上市公司`）。
# 官方后缀（部/局/委/厅）不在此列 —— 它们的词头本来就是地名/职能名。
_PROPER_SUFFIX = ("有限公司", "股份公司", "公司", "集团", "中心", "医院", "大学", "学院")
# 专名性词头允许的词性：名词 / 地名 / 人名 / 其他专名 / 简称 / 处所 /
# 习用语 / **方位词**。
# 方位词必须放进来：`南方科技大学`（南方/f + 科技 + 大学）是标准的"方位词 + 专名"，
# 挡掉它等于把所有"华东/南方/北方"开头的机构全漏掉。
# 真正的方位描述（`中西部`）由 `_accept_org` 里那条"方位词 + 部"守卫负责，
# 不靠词性区分。
# **不含纯动词 v、动名词 vn、连词 c、副词 d、介词 p、代词 r、助词 u** ——
# 这几类开头的"XX公司"一定是句子片段或类别名，不是具名机构：
#   `驱动公司`（驱动/vn）、`实现归属于上市公司`（实现/v）
#   `投资公司`、`运输公司`、`建筑公司` 同样不是具名 —— 它们缺专名部分。
_PROPER_HEAD_OK = ("n", "ns", "nr", "nz", "nt", "j", "an", "Ng", "s", "l", "f")


@lru_cache(maxsize=4096)
def _has_proper_head(cw: str) -> bool:
    """`XX公司/集团/中心/医院/大学/学院` 里的 XX 像不像**专名**。

    为什么需要这一条：`_ORG_STRONG_TAIL` 里有「公司」，于是正则通道
    （它从任意位置向后吞 2–16 字）会把 `实现归属于上市公司`、
    `驱动公司`、`虽然公司`、`上年同期业绩情况公司` 全部当机构。

    危害会**跨通道扩散**：`_pick_subject` 是"实体最长匹配优先"，
    实体词典里有一条垃圾，整份文档的主体都会被它污染 ——
    实测 `实现归属于上市公司股东的净利润9,895.98万元` 的主体
    从正确的「净利润」变成「实现归属于上市公司」。
    """
    for suf in _PROPER_SUFFIX:
        if cw.endswith(suf):
            head = cw[: -len(suf)]
            # 后缀前面不足 2 字 = "只有后缀"或"虚词 + 后缀"（`系公司`/`指集团`）。
            # 原来写成 `len(cw) > len(suf) + 1` 当循环条件，于是 3 字的
            # `系公司`/`助力公司` **整条跳过了闸门**，直接 return True。
            # 这是"守卫写成了准入条件"的典型错误：不满足条件时不是拒绝，而是放行。
            if len(head) < 2:
                return False
            # 专名部分超过 12 字基本不可能是真机构名。
            # 实测 `关联交易公允金额调整等事项经公司` 的 head 是 14 字，
            # 而且 jieba 把「关联」误标成地名 ns —— 首词词性判据在这里失效，
            # 长度是第二道保险。
            if len(head) > 12:
                return False
            toks = posseg_cut(head)
            if not toks:
                return False
            return toks[0][1].startswith(_PROPER_HEAD_OK)
    return True

_PROVINCES = ("北京", "天津", "上海", "重庆", "河北", "山西", "辽宁", "吉林", "黑龙江",
              "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南", "湖北", "湖南",
              "广东", "海南", "四川", "贵州", "云南", "陕西", "甘肃", "青海", "台湾",
              "内蒙古", "广西", "西藏", "宁夏", "新疆", "香港", "澳门")


# 机构名的**强右边界**，只收**多字**后缀。
#
# 两条排除，都是被真实文档打回来的：
#  ① 泛称（企业/部门/机构/政府/组织/工厂/基金）可以出现在名字**中间**，
#     拿它们当右边界会截不断（`…有限公司联营企业` 原样留下）。
#  ② **单字后缀（部/局/委/院/厅/办）绝不能当右边界** ——
#     `主要原因是每年都有部门` 会被截成 `主要原因是每年都有部`，
#     而"部"在 `_ORG_STRONG_TAIL` 里，于是整条垃圾通过了专名闸门。
#     留出集 orgs 精确率因此从 1.00 掉到 0.78（4 条误报全是这个形态）。
#     截尾只在"后缀后面还有字"时生效，所以真机构 `住房城乡建设部` 不受影响。
_ORG_TAIL_STRONG = re.compile(
    r".*(?:有限公司|股份公司|公司|集团|银行|大学|学院|研究院|研究所|科学院|"
    r"医院|出版社|实验室|委员会|管理局|监管局|总局|事务所|总署|公署|分署|"
    r"基金会|协会|学会|中心)")


def _clean_org(w: str) -> str:
    """切除机构名前置的功能词/动词片段；若整句被吞（仍含动词）返回空串。

    正则通道与词性标注（nt）通道共用，避免两套口径分裂。
    先切（剩 ≥1 字即可），再统一用 len<3 拒掉被切短的残片，
    否则"低于部门"这类短片段会因"剩 2 字<3"被守卫挡住而漏网。
    """
    changed = True
    while changed:
        changed = False
        for prefix in _ORG_TRIM:
            if w.startswith(prefix) and len(w) - len(prefix) >= 1:
                w = w[len(prefix):]
                changed = True
                break
    w = re.sub(r"^\d{1,4}年?被?", "", w)
    # 机构名后面常跟修饰语，正则会把它们一起吞进来：
    #   `四川神鸟尚医云科技有限公司联营企业`
    #   `XX有限公司全资子公司`
    # 截到**最后一个强后缀**为止 —— 后缀是机构名的右边界，之后的内容属于下一句。
    # 用强后缀而不是完整 `_ORG_SUFFIX`：后者含「企业/部门/机构/政府」这些**泛称**，
    # 拿它们当右边界的话，`…有限公司联营企业` 会被判成"以企业结尾"而不截断
    # （实测半年报里这两条都原样留下来了）。
    m = _ORG_TAIL_STRONG.match(w)
    if m and m.end() < len(w):
        w = m.group(0)
    if len(w) < 3 or any(v in w for v in _ORG_CLAUSE_VERB) \
            or any(b in w for b in _ORG_BLOCK):
        return ""
    return w


def _org_parts(raw: str) -> list[str]:
    """把被并列连接符粘在一起的机构名切开（`市住建局会同市发改委` → 两条）。"""
    return [p for p in _ORG_SPLIT_RE.split(raw) if p]


def _cut_left(w: str) -> str:
    """切掉机构名左侧误吞的人名/动词（`陈守拙从浙江农业大学` → `浙江农业大学`）。

    只在"切完还剩 ≥4 字、且仍以机构后缀收尾"时才切，避免把真名切碎。
    """
    m = _ORG_LEFT_CUT.match(w)
    if m and len(w) - m.end() >= 4 and any(w.endswith(s) for s in _ORG_SUFFIX_TAIL):
        return w[m.end():]
    return w


def _accept_org(w: str, sample: str = "") -> str:
    """机构名清洗 + 泛称过滤 + 描述性中心过滤；不通过返回空串。

    三道守卫共用一份，正则通道与词性标注通道都走这里 ——
    两套口径各写一份必然漂移（项目里已发生多次）。
    """
    cw = _clean_org(_cut_left(w))
    if not cw or cw in _ORG_GENERIC:
        return ""
    # `中国工程院院士` 会被匹配成 `中国工程院院`（"院士"的"院"被当成机构后缀）。
    # 折叠重复的后缀字，只在这一组后缀字上做，避免误伤 `XX公司公司` 之外的真名。
    if len(cw) >= 4 and cw[-1] == cw[-2] and cw[-1] in "院局委办站馆社厅":
        cw = cw[:-1]
    # `浙江东北部局` 是"浙江东北部局部…"被切碎的片段：部+局 不是机构后缀组合
    if re.search(r"部[局委办]$", cw):
        return ""
    # 方位词 + 部 是**地理描述**（`中西部`/`东北部`/`西北部`），不是机构名。
    # `卫生部`/`教育部`/`住房城乡建设部` 的「部」前面不是方位词，不受影响。
    #
    # 这条原来只写在正则通道的 `_org_proper` 里，**词性通道漏了** ——
    # 于是 `中西部/nt` 从另一边进来，成为开发集唯一的机构误报。
    # 判据必须放在两通道共用的 `_accept_org` 里（这是第 6 次"两套口径各写一份"）。
    if re.search(r"[东西南北中](?:[东西南北中])?部$", cw):
        return ""
    if sample and cw.endswith(_ORG_DESCRIPTIVE_TAIL):
        pos = sample.find(cw)
        if pos > 0 and _ORG_COPULA.search(sample[max(0, pos - 6):pos]):
            return ""
    # 专名性闸门放在这里（而不是只放在正则通道的 `_org_proper` 里）：
    # 词性通道同样会产出 `驱动公司/nt` 这种"谓语+公司"的片段。
    # **两个通道各写一份判据必然漂移**（项目里已因此坏过五次）。
    if not _has_proper_head(cw):
        return ""
    return cw


def _drop_suffix_fragments(counter: Counter[str]) -> None:
    """去掉"更长机构名的后缀"这种截断副本。

    `联合国教科文组织` 会被正则从"国"再匹配一次得到 `国教科文组织`；
    `市财政局` 也会带出 `财政局`。两者都进排名 = 同一机构算两次、还多一条假机构。
    **只去后缀关系**（a 是 b 的后缀），不去包含关系 ——
    `中国科学院` 与 `中国科学院大学` 是两个真机构，不能因为包含就砍掉。
    """
    names = list(counter)
    drop = {a for a in names
            if any(b != a and b.endswith(a) and len(b) > len(a) for b in names)}
    for a in drop:
        counter.pop(a, None)


def _load_surnames() -> set[str]:
    """姓氏表按行存储，单字姓氏连写在一行，需拆成字符集合。"""
    names: set[str] = set()
    for line in read_data_file("surnames.txt"):
        if len(line) <= 2:
            names.add(line)
        else:
            names.update(line)
    return names


def _trim_name_tail(w: str) -> str:
    """把 jieba 并进人名的尾字切掉（`张骞通西域` → `张骞通` → `张骞`）。

    只在 3 字、且尾字属于 `_NAME_TRAIL`（通/西/东/行）时切。
    `王小明`/`李建国` 不受影响。
    """
    if len(w) == 3 and w[-1] in _NAME_TRAIL:
        return w[:2]
    return w


def _is_name(w: str, sample: str = "") -> bool:
    """这个 nr 候选到底像不像**人名**。

    挡住三类谓语短语（见 `_NAME_VERB` / `_NAME_BAD_HEAD` / `_NON_NAME_WORDS`），
    并加两条**位置判据**（都要看原文，不能只看词本身）：
      * 后面紧跟数字 → 谓语（`高达2486毫米`、`增至30%`）
      * 后面紧跟「了/着/过」→ 谓语（`查明了一个事实`）
    """
    if not (2 <= len(w) <= 4):
        return False
    if w in _NON_PERSON or w in _NAME_VERB or w in _NON_NAME_WORDS:
        return False
    if w[-1] in _BAD_TAIL:
        return False
    # `任首任` = 任 + 首任（序数），不是名字；`任建国` 不在此列。
    if w[0] == "任" and w[1:] in _NON_NAME_WORDS:
        return False
    if any(w.startswith(p) and len(w) > len(p) for p in _NAME_BAD_HEAD):
        return False
    # 4 字词的前两字如果是**谓语动词**，整条是"谓语 + 宾语"：
    # `查明真相`（查/nr + 明真相）不是人名。
    # 2 字的不做这个检查 —— `王建设` 的尾两字正是「建设」，会被误杀。
    if len(w) == 4 and w[:2] in _NAME_VERB:
        return False
    # 注意：**不要**在这里加"尾两字是动词就否决"。
    # `王建设` 的尾两字正是「建设」，会被误杀；而 `司公布` 这类并名已经在
    # 合并通道用"双字动词不合并"挡住了（那条守卫更精确：它看的是分词结果）。
    if sample:
        pos = sample.find(w)
        if pos >= 0:
            nxt = sample[pos + len(w): pos + len(w) + 1]
            if nxt and (nxt.isdigit() or nxt in "０１２３４５６７８９"):
                return False
            if nxt in "了着过":
                return False
            # `C罗将` / `J罗回` —— 首字是**音译名的一部分**，不是中文姓氏。
            # jieba 会把 `C罗将自己与主教练` 切成 `C/eng + 罗将/nr`，
            # 于是「罗将」「罗回」「罗台阶」全成了人名（体育报道实测）。
            # 判据是"前一个字符是拉丁字母" —— 语言层通用，不写体育词表。
            if pos > 0 and sample[pos - 1].isascii() and sample[pos - 1].isalpha():
                return False
            # `达到高峰` / `处于低谷` —— 被这些谓词直接带的是普通名词（峰值/谷值），
            # 不是人名。人名不会被"达到"支配。
            prev = sample[max(0, pos - 3):pos]
            if prev.endswith(("达到", "创下", "处于", "迎来", "形成", "出现",
                              "陷入", "进入", "掀起", "攀上", "步入")):
                return False
            # `使用高峰时段` / `低谷时期` —— 直接带时间名词的是普通名词，不是人名。
            if sample[pos + len(w): pos + len(w) + 2] in (
                    "时段", "时期", "阶段", "季节", "期间", "时刻", "时间"):
                return False
    return True


def _first_chapter(model: DocumentModel, name: str) -> str:
    for title, text in model.chapter_texts():
        if name in text:
            return title
    return ""


def _top(counter: Counter[str], model: DocumentModel, limit: int, key: str = "name") -> list[dict]:
    out = []
    for word, count in counter.most_common(limit):
        if len(word) < 2 or is_stopword(word):
            continue
        out.append({"name": word, "count": count, "chapter": _first_chapter(model, word)})
    return out


def extract_entities(model: DocumentModel, cfg: Config) -> dict:
    text = model.text()
    # **标题必须进实体样本**：公文/报告/财报的主体常常只出现在标题里
    # （`# 市生态环境局 2024 年度工作总结`、`# 星辰科技 2024 年度经营情况摘要`），
    # 而 `model.text()` 不含标题 —— 这两份文档的机构因此整条漏抽。
    title = (getattr(model, "title", "") or "").strip()
    sample = ((title + "\n" + text) if title else text)[:_SAMPLE_LIMIT]
    surnames = _load_surnames()

    persons: Counter[str] = Counter()
    orgs: Counter[str] = Counter()
    places: Counter[str] = Counter()
    times: Counter[str] = Counter()
    person_candidates: Counter[str] = Counter()

    toks = [(w.strip(), f) for w, f in posseg_cut(sample)]
    # jieba 已标 nr、且是从「并名词」里切出来的（`张骞通` → `张骞`），
    # 不再要求姓氏开头 —— `玄奘` 这种非姓氏首字的法名也要能进。
    trusted: set[str] = set()

    for w, flag in toks:
        if not w or len(w) < 2:
            continue
        if flag.startswith("nr") and 2 <= len(w) <= 4:
            cand = _trim_name_tail(w)
            if cand != w:
                if _is_name(cand, sample):
                    person_candidates[cand] += 1
                    trusted.add(cand)
            elif _is_name(w, sample) and (w[0] in surnames or len(w) >= 3):
                # 2 字名必须姓氏开头（否则「皇帝」「太后」这类也会进来）；
                # 3–4 字放开，否则 `斯坦因`/`伯希和` 这类音译名永远抽不到。
                person_candidates[w] += 1
        elif flag == "nt" and len(w) >= 2:
            # 机构名必须带机构特征字，且不能是"这里成为…中心"这类被误标的整句
            if (any(w.endswith(s) for s in _ORG_SUFFIX_TAIL) or any(h in w for h in _ORG_HINT)) \
                    and len(w) <= 12:
                for part in _org_parts(w):
                    cw = _accept_org(part, sample)
                    if cw:
                        orgs[cw] += 1
        elif flag == "ns" and 2 <= len(w) <= 8:
            # 3 字以上沿用完整后缀表；2 字只认强后缀
            # （`城市`/`外国`/`三省`/`蓝海`/`重镇` 的后缀太泛，不能作判据）
            if len(w) >= 3:
                if any(w.endswith(s) for s in _PLACE_SUFFIX):
                    places[w] += 1
            elif w[-1] in _PLACE_STRONG_TAIL:
                places[w] += 1
        elif flag == "nz" and 3 <= len(w) <= 8:
            # 景点名常被标成 nz（`月牙泉`），只认实体景观后缀
            if w[-1] in _PLACE_NZ_TAIL:
                places[w] += 1
        elif flag == "t":
            times[w] += 1

    # 地名合并：jieba 会把复合地名切成两段。
    #   ① ns + ns：`浙江/ns 绍兴/ns`、`西北/ns 五省/ns`。
    #      **第二段本身已是完整地名时不合并** —— 否则会造出 `中国甘肃省` 这种
    #      冗余复合名（gold 里只有 `甘肃省`）。判据：第二段没有地名后缀，
    #      或以数词开头（`五省` 不是地名，`南京市` 是）。
    #   ② ns + 地理通名：`长三角/ns 地区/n`。
    for i in range(len(toks) - 1):
        a, fa = toks[i]
        b, _fb = toks[i + 1]
        if fa != "ns" or len(a) < 2 or not re.fullmatch(r"[\u4e00-\u9fa5]{2,8}", a):
            continue
        joinable = b in _GEO_GENERIC
        if not joinable:
            joinable = (_fb == "ns" and len(b) >= 2
                        and (not any(b.endswith(s) for s in _PLACE_SUFFIX)
                             or b[0] in _GEO_NUM_HEAD))
        if joinable and len(a + b) <= 8:
            places[a + b] += 1

    # jieba 常把姓名切成「姓/nr + 名/a|n|v」：`陈/nr 守拙/a`、`张/q 明远/a`、
    # `孙/zg 立言/n`、`氾/yg 腾/v`。合并它们是 recall 的主要来源。
    # **只在姓氏字本身被标成 nr/q/zg/yg 时才合并** —— 这条守卫很关键：
    # `向/p`、`和/c` 这类功能词不会被误并成人名（`向前`、`和平` 因此安全）。
    for i in range(len(toks) - 1):
        w, f = toks[i]
        if len(w) != 1 or w not in surnames or f not in ("nr", "q", "zg", "yg"):
            continue
        nxt, _nf = toks[i + 1]
        if not re.fullmatch(r"[\u4e00-\u9fa5]{1,2}", nxt):
            continue
        if nxt[0] in _GIVEN_BAD or nxt in _NON_NAME_WORDS:
            continue
        # 名字部分必须是名词性词性。双字动词（`司`+`公布`）、副词（`段`+`几乎`）、
        # 数词（`连`+`一棵`）一律不合并；**单字动词可以**（`氾`+`腾/v` 是真名）。
        if _nf not in ("n", "nr", "a", "zg", "yg", "vn") \
                and not (len(nxt) == 1 and _nf.startswith("v")):
            continue
        cand = w + nxt
        # 词典里它是普通词（n/v/a…）→ "姓氏字 + 常用词"拼出来的假人名（车间/管理层）。
        dt = dict_tag(cand)
        if dt and not dt.startswith("nr"):
            continue
        if _is_name(cand, sample):
            person_candidates[cand] += 1

    # 有称谓或言说动词上下文的证据词（可信度更高）
    def trim_name(chunk: str) -> str:
        """从"负责人李文博"这类片段里截出真正的人名（以姓氏开头的后缀）。"""
        for length in (3, 2):
            if len(chunk) >= length:
                cand = chunk[-length:]
                if cand[0] in surnames and cand[-1] not in _BAD_TAIL:
                    return cand
        return ""

    evidence: set[str] = set()
    for pattern in (_PERSON_RE, _SPEECH_RE):
        for m in pattern.finditer(sample):
            w = trim_name(m.group(0))
            # 证据通道也要过 `_is_name`：`担任首任主任` 会被截成「任首任」，
            # 不过这道守卫就会当成一个人名。
            if w and _is_name(w, sample):
                evidence.add(w)

    def is_era(name: str) -> bool:
        """年号/朝代：后面直接跟"年"或"年间"的一律不是人名（如"元鼎六年""贞观年间"）。"""
        return bool(re.search(re.escape(name) + r"[一二三四五六七八九十\d]{0,4}\s*年", sample))

    for w, c in person_candidates.items():
        if w in _NON_PERSON or is_era(w):
            continue
        # 保留条件：首字为常见姓氏，或存在称谓/言说上下文证据，
        # 或来自"并名切尾"（`玄奘西` → `玄奘`，首字不是姓氏但 jieba 已标 nr）
        if w[0] in surnames or w in evidence or w in trusted:
            persons[w] += c
    for w in evidence:
        persons[w] += 1

    # 正则通道的专名性闸门：必须以地名/行政区划前缀开头。
    # 地名不写词表 —— 用本文档自己的 ns/nt 词判断（`敦煌研究院` 靠 `敦煌/ns` 通过）。
    place_heads = {w for w, f in toks if f in ("ns", "nt") and len(w) >= 2}

    def _org_proper(cw: str) -> bool:
        """这个正则匹配到底像不像**具名机构**（而不是"类别描述"）。"""
        # 官方机构名里「和/及」是合法的（`市发展和改革委员会`），
        # 只有非官方后缀（`卫生和社`/`文化和社`）才把它当垃圾标记。
        official = cw.endswith(("委员会", "政府", "管理局", "监管局", "总局",
                                "法院", "检察院", "办公室"))
        junk = [k for k in _ORG_JUNK
                if k not in ("和", "及") or not official]
        if any(k in cw for k in junk) or _ORG_LEVEL.search(cw):
            return False
        if cw[0] in _ORG_BAD_HEAD or cw.startswith(_ORG_BAD_PREFIX):
            return False
        # `中国甘肃省西北部` / `但中西部` —— 方位词 + 部 是地理描述，不是机构名。
        # `卫生部`/`教育部`/`住房城乡建设部` 的「部」前面不是方位词，不受影响。
        if re.search(r"[东西南北中](?:[东西南北中])?部$", cw):
            return False
        # 「公司 / 集团 / 中心 / 医院 / 大学 / 学院」这几个后缀太宽泛：
        # 任何「谓语 + 公司」都能拼出一个假机构。财报 PDF 实测一次性产出
        # `实现归属于上市公司`、`驱动公司`、`虽然公司`、`上年同期业绩情况公司`。
        #
        # 危害不止是实体列表难看 —— 它们会顺着 `_pick_subject` 的
        # 「实体最长匹配优先」进入主体抽取，把本来正确的 `净利润` 挤掉。
        # 实测：`实现归属于上市公司股东的净利润9,895.98万元` 的主体
        # 被夺成 `实现归属于上市公司`，而单独调 `_pick_subject` 给的是 `净利润`。
        # **实体词典里一条垃圾，会污染整份文档的主体。**
        if not _has_proper_head(cw):
            return False
        return (cw[:2] in place_heads or cw.startswith(_ORG_ADMIN_HEAD)
                or cw.startswith(_ORG_KNOWN_HEAD)
                or cw.endswith(_ORG_STRONG_TAIL)
                # **只认开头**的国字号。原来是"含国家/中国即可"，
                # 于是 `要坚持以习近平新时代中国特色社` 因为含「中国」被放进来。
                or cw.startswith(_ORG_NATIONAL))

    for m in _ORG_RE.finditer(sample):
        for part in _org_parts(m.group(0)):
            cw = _accept_org(part, sample)
            if cw and _org_proper(cw):
                orgs[cw] += 1
    _drop_suffix_fragments(orgs)
    # 省级行政区只作**补漏**：已被词性标注抓到的（"北京市"）不重复加，
    # 且要避开"内蒙古大学"这类把地名包进机构名的情况。
    # 无脑全量匹配会把输出从 17 条撑到 35 条，精确率掉一半，净收益是负的。
    for p in _PROVINCES:
        if p not in sample or any(p in k for k in places):
            continue
        if re.search(re.escape(p) + r"(?:大学|学院|工业|农业|师范|民族|医科)", sample) \
                and not re.search(re.escape(p) + r"(?:省|市|自治区|特别行政区)", sample):
            continue
        places[p] += sample.count(p)
    for pattern in _TIME_RES:
        for m in pattern.finditer(sample):
            times[re.sub(r"\s+", "", m.group(0))] += 1

    amounts: Counter[str] = Counter()
    for m in NUM_RE.finditer(text):          # 与事实层共用同一套单位表，避免口径分裂
        amounts[re.sub(r"\s+", "", m.group(0))] += 1

    limit = cfg.top_entities
    return {
        "persons": _top(persons, model, limit),
        "orgs": _top(orgs, model, limit),
        "places": _top(places, model, limit),
        "times": _top(times, model, limit),
        "amounts": _top(amounts, model, limit),
        "counts": {
            "persons": len(persons),
            "orgs": len(orgs),
            "places": len(places),
            "times": len(times),
            "amounts": len(amounts),
        },
    }
