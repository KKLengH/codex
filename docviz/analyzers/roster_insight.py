"""名单型文档的专项分析：导师要的那六类图。

## 为什么单独一个模块

`findings.py` 的职责是"从记录集里找统计视角"，它对任何表格都一视同仁。
但导师要的这六项**只对科研立项名单成立**：

    学校完整排名 / 分学科关键词 / 地域格局 / 分学科词云 / 往年对比 / 热点词

它们的共同点是**需要知道"哪一列是学校、哪一列是学科、哪一列是题目"**——
这是场景知识，不该塞进通用的选图逻辑里。所以放在这里，由 pipeline 判断
"这是不是一份立项名单"再调用。

## 一条纪律：不写领域词表

本模块只做三件事，都不需要领域知识：

1. **合并**（`_merge_affiliates`）：`北京大学人民医院` → `北京大学`。
   判据是"第一个『大学/学院』之前的部分"，是**构词规则**，不是校名清单。
2. **分词**（`hot_words`）：jieba + 语言通用的虚词/研究方法词。
   不预设"数字经济"是一个词——那是领域知识，换个领域就错。
3. **地名匹配**（`region_distribution`）：用**省级行政区名**（34 个，封闭集合）
   去匹配校名。这是行政区划，不是领域词表。
"""

from __future__ import annotations

import re
from pathlib import Path
from collections import Counter
from ..nlp.schema_terms import SCHEMA_DENY as _SHARED_SCHEMA_DENY, is_empty_keyword

# 省级行政区（全称 + 常见简称）。这是**封闭集合**，全国就 34 个，
# 不会因为换一份文档就变，所以不违背"不写领域词表"。
_PROVINCES: tuple[str, ...] = (
    "北京", "天津", "河北", "山西", "内蒙古", "辽宁", "吉林", "黑龙江",
    "上海", "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南",
    "湖北", "湖南", "广东", "广西", "海南", "重庆", "四川", "贵州",
    "云南", "西藏", "陕西", "甘肃", "青海", "宁夏", "新疆",
    "香港", "澳门", "台湾",
)

# 城市 → 省份。**这是行政区划，不是领域词表**：全国地级市就那么多，
# 换任何一份文档都不会变。只收录直辖市、省会、计划单列市 —— 高校密集的那批。
_CITY_TO_PROVINCE: dict[str, str] = {
    "北京": "北京", "上海": "上海", "天津": "天津", "重庆": "重庆",
    "南京": "江苏", "苏州": "江苏", "无锡": "江苏", "徐州": "江苏",
    "杭州": "浙江", "宁波": "浙江", "温州": "浙江",
    "合肥": "安徽", "芜湖": "安徽",
    "福州": "福建", "厦门": "福建", "泉州": "福建",
    "南昌": "江西", "济南": "山东", "青岛": "山东", "烟台": "山东",
    "郑州": "河南", "开封": "河南", "洛阳": "河南",
    "武汉": "湖北", "宜昌": "湖北", "长沙": "湖南", "湘潭": "湖南",
    "广州": "广东", "深圳": "广东", "珠海": "广东", "汕头": "广东",
    "南宁": "广西", "桂林": "广西", "海口": "海南",
    "成都": "四川", "绵阳": "四川", "贵阳": "贵州", "昆明": "云南",
    "拉萨": "西藏", "西安": "陕西", "兰州": "甘肃", "西宁": "青海",
    "银川": "宁夏", "乌鲁木齐": "新疆", "呼和浩特": "内蒙古",
    "沈阳": "辽宁", "大连": "辽宁", "长春": "吉林", "哈尔滨": "黑龙江",
    "太原": "山西", "石家庄": "河北", "保定": "河北",
}

# 校名里**不含地名**的常见高校（校名与所在地无字面关系）。
# 这一批只能靠映射，没有任何构词规则能推出来：
#   `复旦` 不在上海两个字里、`南开` 不是天津的地名、`暨南` 在广州。
# 只收确实需要的，且**只用于地域归属**，不参与任何抽取或统计。
_NAME_HINTS: dict[str, str] = {
    "中国社会科学院": "北京", "中国科学院": "北京", "中国社科院": "北京",
    "复旦": "上海", "同济": "上海", "华东师范": "上海", "东华": "上海",
    "上海交通": "上海", "华东理工": "上海", "华东政法": "上海",
    "南开": "天津", "天津大学": "天津",
    "暨南": "广东", "中山大学": "广东", "华南理工": "广东", "华南师范": "广东",
    "华侨": "福建", "厦门": "福建",
    "中南财经政法": "湖北", "中南民族": "湖北", "华中科技": "湖北",
    "华中师范": "湖北", "华中农业": "湖北", "武汉": "湖北",
    "国防科技": "湖南", "中南大学": "湖南", "湖南大学": "湖南",
    "东南": "江苏", "河海": "江苏", "南京": "江苏", "中国矿业": "江苏",
    "浙江": "浙江", "安徽": "安徽", "合肥工业": "安徽",
    "山东": "山东", "中国海洋": "山东", "中国石油": "山东",
    "郑州": "河南", "河南": "河南",
    "四川": "四川", "电子科技": "四川", "西南财经": "四川",
    "西南交通": "四川", "西南科技": "四川",
    "西南大学": "重庆", "重庆": "重庆",
    "西北大学": "陕西", "西北工业": "陕西", "西安": "陕西",
    "陕西师范": "陕西", "长安": "陕西", "西安交通": "陕西",
    "兰州": "甘肃", "东北师范": "吉林", "吉林": "吉林", "延边": "吉林",
    "东北大学": "辽宁", "大连": "辽宁", "辽宁": "辽宁",
    "哈尔滨": "黑龙江", "黑龙江": "黑龙江", "东北林业": "黑龙江",
    "东北农业": "黑龙江", "东北财经": "辽宁",
    "内蒙古": "内蒙古", "广西": "广西", "云南": "云南", "贵州": "贵州",
    "海南": "海南", "新疆": "新疆", "西藏": "西藏", "青海": "青海",
    "宁夏": "宁夏", "山西": "山西", "河北": "河北", "南昌": "江西",
    # **校名完全不含地名的名校。** 这一批没有任何构词规则能推出来：
    # `清华` 不在"北京"两个字里，`人大` 是"中国人民大学"的简称，
    # `中国农业大学` 在北京、`中国海洋大学` 在青岛 —— "中国XX大学"不能统一映射。
    # 不补这一批，地域图会严重失真：实测北京 229 项输给上海 253 项，
    # 就是因为北京的名校（清华/北大/人大/农大）全落进了"未识别"。
    "清华": "北京", "北京大学": "北京", "人民大学": "北京",
    "中国农业": "北京", "中央民族": "北京", "中央财经": "北京",
    "对外经济贸易": "北京", "中国政法": "北京", "中国传媒": "北京",
    "中央戏剧": "北京", "中央音乐": "北京", "中央美术": "北京",
    "首都": "北京", "中国社会科": "北京", "国防大学": "北京",
    "军事科学": "北京", "华北电力": "北京", "中国青年政治": "北京",
    "中国科学技术": "安徽", "国防科技": "湖南",
    "中国海洋": "山东", "中国石油大学": "山东",
    "中国矿业大学": "江苏", "中国药科": "江苏",
    "中国地质大学": "湖北", "中国民航": "天津",
}


_UNIV_CACHE: dict[str, str] | None = None


def _univ_table() -> dict[str, str]:
    """模型标注的「高校 → 省份」表（`docviz/data/univ_province.json`）。

    **为什么要有这张表**：规则能覆盖 87.4%（省名 / 城市名 / 已知简称），
    剩下的是 `西南政法大学`（重庆）、`石河子大学`（新疆）、`北方民族大学`（宁夏）
    这类 —— 规则判不出，但这些都是真实高校，模型肯定知道。

    表由 `tools/build_univ_province.py` 生成：模型标注 + 规则交叉校验，
    **落盘成文件**，以后直接查，不用每次重跑模型。表是人可以看、可以改的。
    """
    global _UNIV_CACHE
    if _UNIV_CACHE is None:
        try:
            import json

            fp = Path(__file__).resolve().parents[1] / "data" / "univ_province.json"
            _UNIV_CACHE = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            _UNIV_CACHE = {}
    return _UNIV_CACHE


def _province_of(name: str) -> str:
    """从一个单位名判断所在省份。判不出来返回空串。

    三级匹配，从严到宽：
      ① 省级行政区名直接出现在校名里（`四川大学` → 四川）；
      ② 城市名（`厦门大学` → 厦门 → 福建）；
      ③ 校名简称映射（`复旦` → 上海，`南开` → 天津）。
    """
    s = (name or "").strip()
    if not s:
        return ""
    for p in _PROVINCES:
        if p in s:
            return p
    for city, prov in _CITY_TO_PROVINCE.items():
        if city in s:
            return prov
    for hint, prov in _NAME_HINTS.items():
        if hint in s:
            return prov
    # ④ 查模型标注表（覆盖规则判不出的真实高校）
    tbl = _univ_table()
    if s in tbl:
        return tbl[s]
    base = re.sub(r"[（(].*?[)）]", "", s).strip()
    if base in tbl:
        return tbl[base]
    return ""


# 让模型给"规则判不出"的单位补省份。与 tools/build_univ_province.py 同一套
# prompt 与校验 —— 但**搬到运行时**，遇到新名单自动补，不用事先跑工具。
_UNIV_LABEL_SYS = """你会看到一批中国高校 / 科研机构的名字。请标注每个单位所在的省份（省级行政区）。

【硬性要求】
1. 只输出 JSON：{"单位名": "省份", ...}
2. 省份用**简称**，只能从这 34 个里选：北京、上海、天津、重庆、河北、山西、内蒙古、
   辽宁、吉林、黑龙江、江苏、浙江、安徽、福建、江西、山东、河南、湖北、湖南、广东、
   广西、海南、四川、贵州、云南、西藏、陕西、甘肃、青海、宁夏、新疆、台湾、香港、澳门
3. **不确定就写空字符串 ""，绝对不要猜。**
4. 党校 / 社科院 / 研究院按实际所在地标。

注意：有些单位名含地名（`曲阜师范大学` 在山东），有些完全不含（`复旦` 在上海）。"""


def _check_province(name: str, prov: str) -> bool:
    """本地校验模型标的省份 —— 模型说错也不能污染统计。

    ① 必须落在 34 个省级行政区里；
    ② 名字里含已知城市（`曲阜` → 山东）时，标出的省必须与之一致。
    """
    if prov not in _PROVINCES:
        return False
    for city, p2 in _CITY_TO_PROVINCE.items():
        if city in name and p2 != prov:
            return False
    return True


def _save_univ_table(add: dict) -> None:
    """把新标的结果并进本地表：同一所学校只问一次模型。"""
    global _UNIV_CACHE
    if not add:
        return
    tbl = dict(_univ_table())
    tbl.update(add)
    try:
        import json

        fp = Path(__file__).resolve().parents[1] / "data" / "univ_province.json"
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(
            json.dumps(tbl, ensure_ascii=False, indent=1, sort_keys=True),
            encoding="utf-8",
        )
    except Exception:
        pass          # 只读目录（打包分发）写不进去，不影响本次结果
    _UNIV_CACHE = tbl


def expand_univ_table(units, cfg, batch: int = 40) -> int:
    """规则判不出省份的单位，问模型补上，结果落盘。返回新增条数。

    **只做查表补充，不做推断**：模型只能从 34 个省级行政区里选一个，
    选完再过本地交叉校验。不合格直接丢 —— 少一个省，好过挂错一个省。

    没有这一步时，任何"新"名单的地域覆盖率都会掉回 87% 左右
    （`univ_province.json` 里的 206 所只覆盖当初那一份名单），
    而剩下的全是真实高校，不该被当成"无法归属"。

    **为什么要跑两轮**：一次 60 个名字的调用实测出现过"只回 10 条"的情况
    （输出被截断，不报错）。一轮做完后把还没标上的再问一遍，成本很低
    （第二轮通常只剩几条），但能把这种静默截断补回来。
    """
    if cfg is None or not getattr(cfg.llm, "extract_ready", False):
        return 0
    unknown = sorted({str(u).strip() for u in units
                      if str(u).strip() and not _province_of(str(u).strip())})
    if not unknown:
        return 0
    try:
        from .llm_extract import chat_json
    except Exception:
        return 0
    added = 0
    for _ in range(2):
        todo = [u for u in unknown if not _province_of(u)]
        if not todo:
            break
        for i in range(0, len(todo), batch):
            chunk = todo[i:i + batch]
            try:
                out = chat_json(_UNIV_LABEL_SYS, "单位名：\n" + "\n".join(chunk),
                                cfg, temperature=0.0,
                                audit=getattr(cfg, "llm_audit", None))
            except Exception:
                continue
            if not isinstance(out, dict):
                continue
            pool = set(chunk)
            got = {}
            for k, v in out.items():
                k = str(k).strip()
                v = str(v or "").strip()
                if k in pool and v and _check_province(k, v):
                    got[k] = v
            if got:
                _save_univ_table(got)
                added += len(got)
    return added


# 语言通用的停用词：虚词 + 研究方法词。
# **不含任何领域词**——"数字""治理""韧性"这些是要被统计出来的结果，
# 不能预先当停用词删掉，否则热点词就成了我们自己的预设。
_STOP = set("""
的 了 和 与 及 或 在 对 从 以 为 于 之 其 而 就 都 也 被 把 将 让 使 给 向 由
一个 一种 一些 一项 这个 那个 这些 那些 我们 他们 它们 自己 什么 如何 怎么
研究 分析 探讨 探索 考察 审视 思考 初探 浅析 浅谈 试论 论 析 探析 探论
基于 面向 视角 视域 视野 背景 语境 框架 维度 层面 问题 现状 对策 路径
机制 机理 模式 方法 策略 措施 建议 思考 实践 案例 实证 调查 报告 综述
及其 以及 以上 以下 其中 方面 情况 关系 影响 作用 意义 价值 特点 特征
我国 中国 国家 社会 发展 建设 推进 提升 加强 完善 优化 促进 推动 实现
视阈 视域 视野 逻辑 进路 向度 范式 构建 建构 体系 理论 实践 探索 阐释
整理 发掘 考据 辑录 校勘 释读 笺注 汇编 编年 目录 索引 述评 综述 概览
""".split())

# 名单表头 / 版式词。题名热点只统计研究内容，这些词再高频也不是研究主题。
# 离线必过滤；有模型时只在这张表之外做「是不是术语」的取舍，不能把它们放回来。
_SCHEMA_DENY = set("""
项目 名称 课题 大学 学院 学校 高校 院校 山东省 招标
一般项目 重点项目 青年项目 重大项目 重大招标 招标项目 重大招标项目
项目名称 课题名称 项目类别 项目类型 项目负责人
负责人 申请人 工作单位 依托单位 主管单位 所在单位 责任单位 承担单位
序号 批准号 立项 名单 类别 类型 学科 门类 规划 社科 拟立项
""".split())
_SCHEMA_DENY |= _SHARED_SCHEMA_DENY
_STOP |= _SCHEMA_DENY


def _blocked_hot(word: str) -> bool:
    """结构词不得进入题名热点。短的「××项目」同样丢掉。"""
    w = (word or "").strip()
    if not w or w in _STOP or w in _SCHEMA_DENY:
        return True
    if is_empty_keyword(w):
        return True
    if w.endswith("大学") or w.endswith("学院"):
        return True
    return False


# ---------------------------------------------------------------- 学校排名

_ORG_SUFFIX = ("大学", "学院", "学校", "研究院", "研究所", "党校", "社科院")


def _merge_affiliates(name: str) -> str:
    """把附属单位并回主体：`北京大学人民医院` → `北京大学`。

    判据是**构词规则**（第一个机构后缀之前的部分），不是校名清单：
    `XX大学附属YY医院`、`XX大学YY学院`、`XX学院ZZ中心` 都是同一所主体校。

    实测 2023 年国社科名单：`北京大学` / `北京大学人民医院` /
    `北京大学第三医院` / `北京大学深圳研究生院` 是四条，不合并的话
    北京大学在排名里会被拆成四份，直接掉出前列。
    """
    s = (name or "").strip()
    if not s:
        return ""
    for suf in _ORG_SUFFIX:
        i = s.find(suf)
        if i > 0:
            return s[: i + len(suf)]
    return s


def school_ranking(rs, unit_col: str, top_n: int = 30,
                   type_col: str = "") -> dict:
    """学校完整排名。

    返回两样东西：图上用的 Top N，和完整列表（报告里做成可搜索的表）。
    **口径必须写在返回值里**，因为"按立项数排"和"按经费排"结果完全不同，
    而国社科名单里根本没有经费字段。
    """
    rows = list(getattr(rs, "rows", []) or [])
    if not rows or unit_col not in (getattr(rs, "columns", []) or []):
        return {}
    raw = Counter()
    merged_map: dict[str, set] = {}
    for r in rows:
        v = str(r.get(unit_col, "")).strip()
        if not v:
            continue
        m = _merge_affiliates(v)
        raw[m] += 1
        merged_map.setdefault(m, set()).add(v)
    if not raw:
        return {}

    total = sum(raw.values())

    # **按项目类别拆开。** 只看总数会漏掉最有信息量的那层结构：
    # 参考文章里「四川大学 61 项，其中青年 29」和「山东大学 51 项，其中重点 7」
    # 是两种完全不同的格局。只排总数看不出这个。
    by_type: dict[str, Counter] = {}
    type_labels: list[str] = []
    if type_col and type_col in (getattr(rs, "columns", []) or []):
        for r in rows:
            u = _merge_affiliates(str(r.get(unit_col, "")).strip())
            ty = str(r.get(type_col, "")).strip()
            if not u or not ty:
                continue
            by_type.setdefault(u, Counter())[ty] += 1
            if ty not in type_labels:
                type_labels.append(ty)
        # 类别按出现次数排序，最多的排前面
        _cnt = Counter()
        for c in by_type.values():
            _cnt.update(c)
        type_labels = [k for k, _ in _cnt.most_common()]

    items = [{"name": k, "count": v, "share": round(v / total * 100, 2),
              "variants": len(merged_map[k]),
              "by_type": [{"label": lb, "count": by_type.get(k, {}).get(lb, 0)}
                          for lb in type_labels] if type_labels else []}
             for k, v in raw.most_common()]
    merged_groups = sum(1 for v in merged_map.values() if len(v) > 1)
    return {
        "unit": "项",
        "total": total,
        "distinct": len(items),
        "top": items[:top_n],
        "all": items,
        "type_labels": type_labels,
        "merged_groups": merged_groups,
        # 口径写死在这里，模板直接渲染，避免"这张图按什么排的"说不清
        "caliber": (f"按立项数排序（{total:,} 项 / {len(items):,} 个单位）；"
                    f"附属单位已并回主体校（合并 {merged_groups} 组）；"
                    "名单中没有经费字段，故未按金额加权"),
    }


# ---------------------------------------------------------------- 热点词

# 能当"研究主题"的词性。**只留名词类** —— 动词（识别/嵌入/干预/破解/升级）
# 几乎都是复合词被切碎后的碎片，单独统计会误导。
# 代价是 `治理`/`创新` 这类被 jieba 标成动词的真概念会从单词表里消失，
# 但它们会以**短语**形式回来（`数字治理` `协同治理` `企业创新`）—— 那反而更准确。
_NOUN_POS = ("n", "nz", "ns", "nt", "nr", "vn", "l")


def _tokens(text: str) -> list[tuple[str, str]]:
    """分词 + 词性 + 停用词过滤。返回 (词, 词性)。"""
    try:
        import jieba.posseg as pseg
    except ImportError:                      # pragma: no cover
        return []
    out = []
    for w, f in pseg.cut(str(text or "")):
        w = w.strip()
        if len(w) < 2 or w in _STOP:
            continue
        if not re.fullmatch(r"[\u4e00-\u9fa5]+", w):
            continue
        out.append((w, f))
    return out


def _tokenize(text: str) -> list[str]:
    """只要名词性成分（兼容旧调用）。结构词在这里就丢掉。"""
    return [w for w, f in _tokens(text) if f in _NOUN_POS and not _blocked_hot(w)]


def _phrases(text: str) -> list[str]:
    """把原文里真正相邻的两个成分合成一个短语。

    ## 为什么必须做这一步

    jieba 的分词粒度是"词"，不是"术语"：
    `风险识别与治理机制研究` → `风险 / 识别 / 治理 / 机制 / 研究`。

    单独统计这些词，榜单会变成
    `治理 313、创新 198、识别 132、嵌入 132、干预 128、破解 143` ——
    **后四个不是研究点，是复合词被切碎后的碎片**，读者一眼就能看出不对。

    合成短语后变成 `数字经济 49、中国式现代化 45、民族地区 42、协同治理 32、
    乡村振兴 26` —— 这才是能当"研究点"看的东西。

    只合**原文里相邻的两个**（不做三词以上）。若先丢掉动词/介词再拼接，
    「数字经济与乡村振兴」会变成「经济乡村」「乡村协同」这种跨过「与」
    「振兴」的假术语。动词（振兴/治理/识别）可以接在名词后面，
    以便保留「乡村振兴」「协同治理」「风险识别」。
    """
    try:
        import jieba.posseg as pseg
    except ImportError:  # pragma: no cover
        return []
    raw = [(w.strip(), f) for w, f in pseg.cut(str(text or "")) if w and w.strip()]
    second_pos = set(_NOUN_POS) | {"v", "vd", "vg"}
    out, seen = [], set()
    for i in range(len(raw) - 1):
        w1, f1 = raw[i]
        w2, f2 = raw[i + 1]
        if f1 not in _NOUN_POS or f2 not in second_pos:
            continue
        if len(w1) < 2 or len(w2) < 2:
            continue
        if not re.fullmatch(r"[\u4e00-\u9fa5]+", w1) or not re.fullmatch(r"[\u4e00-\u9fa5]+", w2):
            continue
        if _blocked_hot(w1) or _blocked_hot(w2):
            continue
        p = w1 + w2
        if len(p) > 8 or p in seen or _blocked_hot(p):
            continue
        seen.add(p)
        out.append(p)
    return out


# ---------------------------------------------------------------- 学校排名

_ORG_SUFFIX = ("大学", "学院", "学校", "研究院", "研究所", "党校", "社科院")


def _merge_affiliates(name: str) -> str:
    """把附属单位并回主体：`北京大学人民医院` → `北京大学`。

    判据是**构词规则**（第一个机构后缀之前的部分），不是校名清单：
    `XX大学附属YY医院`、`XX大学YY学院`、`XX学院ZZ中心` 都是同一所主体校。

    实测 2023 年国社科名单：`北京大学` / `北京大学人民医院` /
    `北京大学第三医院` / `北京大学深圳研究生院` 是四条，不合并的话
    北京大学在排名里会被拆成四份，直接掉出前列。
    """
    s = (name or "").strip()
    if not s:
        return ""
    for suf in _ORG_SUFFIX:
        i = s.find(suf)
        if i > 0:
            return s[: i + len(suf)]
    return s


def school_ranking(rs, unit_col: str, top_n: int = 30,
                   type_col: str = "") -> dict:
    """学校完整排名。

    返回两样东西：图上用的 Top N，和完整列表（报告里做成可搜索的表）。
    **口径必须写在返回值里**，因为"按立项数排"和"按经费排"结果完全不同，
    而国社科名单里根本没有经费字段。
    """
    rows = list(getattr(rs, "rows", []) or [])
    if not rows or unit_col not in (getattr(rs, "columns", []) or []):
        return {}
    raw = Counter()
    merged_map: dict[str, set] = {}
    for r in rows:
        v = str(r.get(unit_col, "")).strip()
        if not v:
            continue
        m = _merge_affiliates(v)
        raw[m] += 1
        merged_map.setdefault(m, set()).add(v)
    if not raw:
        return {}

    total = sum(raw.values())

    # **按项目类别拆开。** 只看总数会漏掉最有信息量的那层结构：
    # 参考文章里「四川大学 61 项，其中青年 29」和「山东大学 51 项，其中重点 7」
    # 是两种完全不同的格局。只排总数看不出这个。
    by_type: dict[str, Counter] = {}
    type_labels: list[str] = []
    if type_col and type_col in (getattr(rs, "columns", []) or []):
        for r in rows:
            u = _merge_affiliates(str(r.get(unit_col, "")).strip())
            ty = str(r.get(type_col, "")).strip()
            if not u or not ty:
                continue
            by_type.setdefault(u, Counter())[ty] += 1
            if ty not in type_labels:
                type_labels.append(ty)
        # 类别按出现次数排序，最多的排前面
        _cnt = Counter()
        for c in by_type.values():
            _cnt.update(c)
        type_labels = [k for k, _ in _cnt.most_common()]

    items = [{"name": k, "count": v, "share": round(v / total * 100, 2),
              "variants": len(merged_map[k]),
              "by_type": [{"label": lb, "count": by_type.get(k, {}).get(lb, 0)}
                          for lb in type_labels] if type_labels else []}
             for k, v in raw.most_common()]
    merged_groups = sum(1 for v in merged_map.values() if len(v) > 1)
    return {
        "unit": "项",
        "total": total,
        "distinct": len(items),
        "top": items[:top_n],
        "all": items,
        "type_labels": type_labels,
        "merged_groups": merged_groups,
        # 口径写死在这里，模板直接渲染，避免"这张图按什么排的"说不清
        "caliber": (f"按立项数排序（{total:,} 项 / {len(items):,} 个单位）；"
                    f"附属单位已并回主体校（合并 {merged_groups} 组）；"
                    "名单中没有经费字段，故未按金额加权"),
    }


# ---------------------------------------------------------------- 热点词

def hot_words(rs, text_col: str, top_n: int = 30,
              prev_counts: dict | None = None, cfg=None) -> dict:
    """从**题目列**算热点词。

    ## 为什么必须只算题目列

    报告原来有"高频关键词"，那是对**全文**算的，于是把单位名和学科名
    一起统计进去了：`中国` 602 次（来自课题名）、`大学` 463 次（来自责任单位）。
    那不是研究热点，是"这份名单里学校名出现了多少次"。

    热点词只能从**课题名称**里算。

    `prev_counts` 传上一年的词频，就能算出"涨得最多"的词——
    这才是导师说的"识别出热点词"。
    """
    rows = list(getattr(rs, "rows", []) or [])
    if not rows or text_col not in (getattr(rs, "columns", []) or []):
        return {}
    # 短语（主）和名词（辅）分开统计。
    # **短语是主列表** —— "数字经济 49"比"数字 230 + 经济 126"有用得多。
    ph: Counter = Counter()
    cnt: Counter = Counter()
    for r in rows:
        s = str(r.get(text_col, ""))
        for w in _phrases(s):
            ph[w] += 1
        for w in _tokenize(s):
            cnt[w] += 1
    # 结构词先剔掉，再决定要不要请模型做「是不是术语」的选择题。
    # 模型没配、或没返回时，本地禁词表仍然生效。
    ph = Counter({k: v for k, v in ph.items() if not _blocked_hot(k)})
    cnt = Counter({k: v for k, v in cnt.items() if not _blocked_hot(k)})
    if not ph and not cnt:
        return {}
    # **短语也要过一遍模型筛。** `_phrases` 是"相邻两词硬拼"，
    # 会拼出 `效应政策`（"效应"+"政策"）、`语言模型`（"大语言模型"被切一半）这种。
    # 和词语共现同一套判据：模型只做"是不是完整术语"的选择题。
    # 模型点名的词如果落在结构词表里，仍然丢掉。
    if cfg is not None and getattr(getattr(cfg, "llm", None), "extract_ready", False):
        if ph:
            _cands = [w for w, _ in ph.most_common(200)]
            _picked = _filter_terms(_cands, cfg)
            if _picked:
                ph = Counter({k: v for k, v in ph.items()
                              if k in _picked and not _blocked_hot(k)})
        if cnt:
            _nc = [w for w, _ in cnt.most_common(200)]
            _np = _filter_terms(_nc, cfg)
            if _np:
                cnt = Counter({k: v for k, v in cnt.items()
                               if k in _np and not _blocked_hot(k)})

    def _pack(counter: Counter, limit: int, min_n: int) -> list[dict]:
        out = []
        for w, c in counter.most_common(limit):
            if c < min_n:
                break
            prev = int((prev_counts or {}).get(w, 0))
            out.append({"word": w, "count": c, "prev": prev,
                        "delta": c - prev if prev_counts else None})
        return out

    # 小样本（演示名单 ~60 行）若仍要求短语 ≥5 / 名词 ≥10，
    # 热点往往只剩 1 个词，题名词云接近空白。按规模降门槛，仍只用真实频次。
    n = len(rows)
    if n >= 200:
        phrase_min, noun_min = 5, 10
    elif n >= 80:
        phrase_min, noun_min = 3, 5
    else:
        phrase_min, noun_min = 2, 2
    items = _pack(ph, top_n, phrase_min) or _pack(cnt, top_n, noun_min)
    # 有上一年的数据时，额外给一份"涨得最多"的排序
    rising = sorted([x for x in items if x["prev"]], key=lambda x: -x["delta"])[:top_n]
    return {
        "total": len(rows),
        "top": items[:top_n],
        "nouns": _pack(cnt, top_n, noun_min),
        "rising": rising if prev_counts else [],
        "has_prev": bool(prev_counts),
        "source_col": text_col,
    }


# ---------------------------------------------------------------- 分学科关键词

def discipline_keywords(rs, disc_col: str, text_col: str,
                        per_disc: int = 10, max_disc: int = 30) -> list[dict]:
    """每个学科的**高频词**和**特色词（lift）**。

    ## 为什么必须有两个列表

    高频词是"这个学科说得最多的词"，但全学科的榜首几乎都是
    `治理 / 创新 / 数字 / 协同` —— 它们**区分不出学科**。

    特色词用 lift 衡量：

        lift(w, d) = (w 在学科 d 里的频率) / (w 在全体里的频率)

    lift = 6 意味着"这个词在 d 里出现的比例，是全体平均的 6 倍"。
    它才回答"**这个学科的指纹是什么**"。

    参考文章里马理论学科的 `思政 ×13.5 / 价值观 ×13.5`、
    管理学的 `旅游 ×6.6 / 低碳 ×4.3`，都是 lift，不是频次。

    ## 门槛

    * 学科内出现 ≥5 次（少于此 lift 不稳）
    * lift ≥ 1.5（否则只是"稍微多一点"，不叫特色）
    """
    rows = list(getattr(rs, "rows", []) or [])
    cols = getattr(rs, "columns", []) or []
    if not rows or disc_col not in cols or text_col not in cols:
        return []

    total = len(rows)
    global_cnt: Counter = Counter()
    buckets: dict[str, Counter] = {}
    disc_n: Counter = Counter()
    for r in rows:
        d = str(r.get(disc_col, "")).strip()
        toks = _tokenize(str(r.get(text_col, "")))
        global_cnt.update(toks)
        if not d:
            continue
        disc_n[d] += 1
        buckets.setdefault(d, Counter()).update(toks)
    if not buckets:
        return []

    out = []
    for d, c in sorted(buckets.items(), key=lambda kv: -disc_n[kv[0]])[:max_disc]:
        nd = disc_n[d]
        top = [{"word": w, "count": v} for w, v in c.most_common(per_disc)]
        sig = []
        for w, v in c.items():
            if v < 5:
                continue
            # 全局频率为 0 不可能（c 是 global 的子集），但保险起见
            gf = global_cnt.get(w, 0) / total
            if not gf:
                continue
            lift = (v / nd) / gf
            if lift < 1.5:
                continue
            sig.append({"word": w, "count": v, "lift": round(lift, 1)})
        sig.sort(key=lambda x: -x["lift"])
        out.append({
            "discipline": d,
            "count": nd,
            "keywords": top,
            "signature": sig[:8],       # 特色词只留 8 个
        })
    return out


# ---------------------------------------------------------------- 地域格局

def region_distribution(rs, unit_col: str) -> dict:
    """从校名推省份。

    ## 为什么从校名推

    立项名单里**没有"省份"这一列**，只有"责任单位"。要出地域图只能从校名推。

    ## 判据

    用**省级行政区名**（34 个，封闭集合）去匹配校名。`四川大学` → 四川、
    `内蒙古大学` → 内蒙古。

    匹配不上的（`复旦`、`同济`、`中国社会科学院`）归"未识别"，
    **并在返回值里报出条数**——不能让它们凭空消失，否则图上加总对不上总数。
    """
    rows = list(getattr(rs, "rows", []) or [])
    if not rows or unit_col not in (getattr(rs, "columns", []) or []):
        return {}
    cnt: Counter = Counter()
    unknown = 0
    for r in rows:
        v = _merge_affiliates(str(r.get(unit_col, "")).strip())
        hit = _province_of(v)
        if hit:
            cnt[hit] += 1
        else:
            unknown += 1
    total = sum(cnt.values()) + unknown
    # **键名不能叫 `items`** —— Jinja2 里 `d.items` 优先解析成 dict 的方法，
    # 报 `'builtin_function_or_method' object is not iterable`。踩过一次。
    regions = [{"region": k, "count": v, "share": round(v / total * 100, 2)}
               for k, v in cnt.most_common()]
    return {
        "unit": "项",
        "total": total,
        "regions": regions,
        "unknown": unknown,
        "unknown_share": round(unknown / total * 100, 1) if total else 0,
        "coverage": round(sum(cnt.values()) / total * 100, 1) if total else 0,
    }


# ---------------------------------------------------------------- 研究对象地域
#
# **和"学校所在省"完全是两件事。**
#   `region_distribution` 回答"哪些省的高校立项多"（供给侧）
#   这一项回答"研究关注哪些区域"（议题侧）
#
# 参考文章里"乡村 172 / 边疆 146 / 西部 104"说的是后者。
#
# 下面这张表是**地理概念**，不是领域词表：乡村/边疆/流域/城市群
# 都是客观的空间范畴，换任何一份社科名单都成立。
_RESEARCH_REGIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("乡村/农村", ("乡村", "农村", "村庄", "农户", "村落", "乡村振兴")),
    ("城乡/县域", ("城乡", "县域", "城镇", "县城", "就地城镇化")),
    ("边疆/边境", ("边疆", "边境", "沿边", "口岸", "边民", "戍边")),
    ("西部", ("西部", "西部大开发")),
    ("民族地区", ("民族地区", "民族区域", "自治区", "民族聚居", "多民族")),
    ("海洋/海岛", ("海洋", "海岛", "深海", "极地", "海域", "蓝色经济")),
    ("流域", ("流域", "黄河", "长江", "珠江", "淮河", "运河")),
    ("东北", ("东北", "老工业基地")),
    ("粤港澳", ("粤港澳", "大湾区")),
    ("长三角", ("长三角", "长江三角洲")),
    ("京津冀", ("京津冀", "雄安")),
    ("城市群/都市圈", ("城市群", "都市圈", "同城化")),
)


def research_regions(rs, text_col: str) -> dict:
    """从**课题名称**里检索地域/空间词，看研究关注哪些区域。

    一项课题可能同时命中多类（"西部地区乡村振兴"同时算乡村和西部），
    所以各分类的计数之和会大于总项数 —— **这一点必须在报告里说明**，
    否则读者会以为加总对不上是算错了。
    """
    rows = list(getattr(rs, "rows", []) or [])
    if not rows or text_col not in (getattr(rs, "columns", []) or []):
        return {}
    total = len(rows)
    hits: Counter = Counter()
    hit_items = 0
    for r in rows:
        s = str(r.get(text_col, ""))
        if not s:
            continue
        matched = False
        for label, words in _RESEARCH_REGIONS:
            if any(w in s for w in words):
                hits[label] += 1
                matched = True
        # 省级行政区单列（剔除"中国"这类宽泛词——它不在省名里，天然排除）
        for p in _PROVINCES:
            if p in s:
                hits[p] += 1
                matched = True
        if matched:
            hit_items += 1
    if not hits:
        return {}
    items = [{"region": k, "count": v, "share": round(v / total * 100, 1)}
             for k, v in hits.most_common(20)]
    return {
        "total": total,
        "hit_items": hit_items,
        "hit_share": round(hit_items / total * 100, 1) if total else 0,
        "regions": items,
        "note": (f"{hit_items:,} 项课题名称含地域词（{hit_items / total * 100:.1f}%）；"
                 "一项课题可能同时命中多类，故各分类之和大于命中项数"),
    }


# ---------------------------------------------------------------- 按项目类别分组

def by_type_profile(rs, type_col: str, text_col: str, disc_col: str = "",
                    top_words: int = 10) -> list[dict]:
    """按项目类别（重点/一般/青年/西部…）分别看研究取向。

    ## 为什么必须分组

    全名单合起来看热词，会被数量最多的那一类主导：
    一般项目占 89%，全名单的"热词"其实就是"一般项目的热词"。
    **重点项目的取向、青年项目的取向会被平均数抹掉。**

    参考文章第五、六节专门做这个，结论是：
    重点项目偏"心理/神经/临床"、青年项目偏"认知/多模态"、
    西部项目偏"方言/语言接触" —— 这些差异在合并统计里一个都看不见。

    ## 判据

    类别计数始终保留（后期资助只有 6 项也要出现在结构里）。
    少于 10 项时不算该类热词，避免把偶发题名当成取向。
    """
    rows = list(getattr(rs, "rows", []) or [])
    cols = getattr(rs, "columns", []) or []
    if not rows or type_col not in cols or text_col not in cols:
        return []

    buckets: dict[str, list] = {}
    for r in rows:
        ty = str(r.get(type_col, "")).strip()
        if ty:
            buckets.setdefault(ty, []).append(r)

    out = []
    for ty, rs_rows in sorted(buckets.items(), key=lambda kv: -len(kv[1])):
        small = len(rs_rows) < 10
        words: list[dict] = []
        if not small:
            cnt: Counter = Counter()
            for r in rs_rows:
                for w in _phrases(str(r.get(text_col, ""))):
                    cnt[w] += 1
            # 小类（如青年项目 14 项）短语很难达到 ≥3；降到 2，仍不够再回退名词频次。
            min_c = 3 if len(rs_rows) >= 40 else 2
            words = [{"word": w, "count": c}
                     for w, c in cnt.most_common(top_words) if c >= min_c]
            if not words:
                tok: Counter = Counter()
                for r in rs_rows:
                    for w in _tokenize(str(r.get(text_col, ""))):
                        tok[w] += 1
                words = [{"word": w, "count": c}
                         for w, c in tok.most_common(top_words) if c >= min_c]
        discs = Counter()
        if disc_col and disc_col in cols:
            for r in rs_rows:
                d = str(r.get(disc_col, "")).strip()
                if d:
                    discs[d] += 1
        out.append({
            "type": ty,
            "count": len(rs_rows),
            "words": words,
            "discs": [{"disc": d, "count": c} for d, c in discs.most_common(5)],
            "small": small,
        })
    return out


# ---------------------------------------------------------------- 词语共现

def _new_words(texts: list[str], min_freq: int = 5,
               min_entropy: float = 1.0) -> tuple[set[str], Counter]:
    """无监督新词发现：用**左右邻字熵**判断一个片段是不是完整的词。

    ## 为什么必须这样

    前三种方案全败在同一件事上：**jieba 不知道"中国式现代化"是一个词**。

    * 单词组合 → `中国式—现代化`（把词切两半）
    * 短语组合 → `中华民族共同体—共同体意识`（同一句话的两个重叠片段）
    * 过滤共享字 → 还是同批题目的不同片段

    ## 原理

    一个片段是不是完整的词，看它**左右两边能接什么字**：

        `中国式`   右边几乎总是接"现代化" → 右邻字很少 → **右熵低** → 不是完整词
        `现代化`   左边能接"中国式/农业/产业/治理…" → 左邻字很多 → **左熵高**
        `数字经济` 左右都能接很多不同的字 → **两侧熵都高** → 是完整词

    这是无监督分词的标准做法（新词发现），不需要任何领域词表。

    ## 两道门槛

    * 频次 ≥ 5（太少的片段熵不可靠）
    * 左右熵都 ≥ 1.0（经验值：熵 < 1 意味着邻字基本固定）

    选出候选后按**长度降序**取，短的真子串直接丢掉
    （有"中国式现代化"就不要"中国式"）。
    """
    import math

    freq: Counter = Counter()
    left: dict[str, Counter] = {}
    right: dict[str, Counter] = {}
    for s in texts:
        clean = re.sub(r"[^\u4e00-\u9fa5]", "", s)
        n = len(clean)
        for L in range(2, 7):
            for i in range(n - L + 1):
                w = clean[i:i + L]
                freq[w] += 1
                left.setdefault(w, Counter())[clean[i - 1] if i > 0 else "^"] += 1
                right.setdefault(w, Counter())[clean[i + L] if i + L < n else "$"] += 1

    def ent(c: Counter) -> float:
        tot = sum(c.values())
        if tot <= 1:
            return 0.0
        return -sum((v / tot) * math.log(v / tot) for v in c.values())

    cands = [w for w, f in freq.items()
             if f >= min_freq and len(w) <= 6
             and ent(left.get(w, Counter())) >= min_entropy
             and ent(right.get(w, Counter())) >= min_entropy]

    # 长词优先，短的真子串丢掉
    cands.sort(key=lambda w: (-len(w), -freq[w]))
    chosen: list[str] = []
    for w in cands:
        if any(w != s and w in s for s in chosen):
            continue
        chosen.append(w)
    return set(chosen), freq


_TERM_SYSTEM = """你会看到一批从立项课题名称里机械切出的候选片段。
请判断每个片段是「完整的研究术语」还是「跨词边界的碎片」。

判断标准：
- 完整术语：能独立表达一个研究概念，可以直接当关键词用
  （如 数字经济、中华民族共同体、共同富裕、乡村振兴、人工智能）
- 碎片：虚词组合、跨词拼接、或只是长术语的一截
  （如 的机制与、与实践、及其、视角下、文化遗产民族、中国式）

**不确定的宁可不选。** 只输出 JSON：{"terms": ["...", "..."]}"""


def _filter_terms(cands: list[str], cfg) -> set[str]:
    """让模型从候选片段里挑出真正的研究术语。

    ## 为什么必须用模型

    前四种纯算法方案全败在同一件事上：**判断不了"内部是不是一个词"**。

    * 左右邻字熵：`的机制与` 左右邻字很丰富（前面能接任何词），熵很高，
      但它是虚词组合 —— 熵只能判断"边界自由度"，判断不了"内部是不是词"。
    * 互信息能补这一刀，但中文多字片段要先解决内部分割，复杂度陡增。

    **而"`的机制与` 不是术语、`数字经济` 是术语"——这件事模型一眼就能判断。**
    它不需要算法，需要语义理解。

    成本：300 个候选一次调用，约 ¥0.01。校验：模型返回的词必须在候选里（防编）。
    """
    if not cands or not getattr(cfg.llm, "extract_ready", False):
        return set()
    try:
        from .llm_extract import chat_json

        out = chat_json(_TERM_SYSTEM, "候选片段：\n" + "、".join(cands), cfg,
                        temperature=0.0,
                        audit=getattr(cfg, "llm_audit", None))
    except Exception:
        return set()
    if isinstance(out, dict):
        out = out.get("terms") or []
    if not isinstance(out, list):
        return set()
    pool = set(cands)
    # **只接受候选里有的**：模型可能顺手改字，改了就不是原文片段
    return {str(x).strip() for x in out
            if str(x).strip() in pool and not _blocked_hot(str(x).strip())}


def word_pairs(rs, text_col: str, top_n: int = 15, cfg=None) -> dict:
    """哪些词经常被放进**同一个题名**里。

    词由 `_new_words` 用左右邻字熵发现（不是 jieba 分词），
    所以 `中国式现代化`、`中华民族共同体` 这类长术语能保持完整。
    """
    rows = list(getattr(rs, "rows", []) or [])
    if not rows or text_col not in (getattr(rs, "columns", []) or []):
        return {}
    texts = [str(r.get(text_col, "")) for r in rows]
    vocab, freq = _new_words(texts)
    if not vocab:
        return {}
    # 取频次最高的 300 个候选，让模型筛一遍（一次调用）
    if cfg is not None:
        # **先按 vocab 过滤，再排序取 Top300。**
        # 写成 `freq.most_common(300)` 再过滤是错的：最高频的片段是
        # `研究`/`机制`/`路径` 这类两字泛词（不在 vocab 里），
        # 取完 Top300 再过滤只剩 3 个。
        top = sorted(vocab, key=lambda w: -freq[w])[:300]
        picked = _filter_terms(top, cfg)
        if picked:
            vocab = picked
    vocab = {w for w in vocab if not _blocked_hot(w)}
    if not vocab:
        return {}

    pairs: Counter = Counter()
    for s in texts:
        clean = re.sub(r"[^\u4e00-\u9fa5]", "", s)
        # 这一题名里出现了哪些词（长的优先，短的若是长的子串就跳过）
        hits = sorted([w for w in vocab if w in clean], key=len, reverse=True)
        keep: list[str] = []
        for w in hits:
            if any(w != k and w in k for k in keep):
                continue
            keep.append(w)
        for i in range(len(keep)):
            for j in range(i + 1, len(keep)):
                a, b = keep[i], keep[j]
                if a > b:
                    a, b = b, a
                pairs[f"{a}—{b}"] += 1
    if not pairs:
        return {}
    total_pairs = len(pairs)
    once = sum(1 for v in pairs.values() if v == 1)
    items = [{"pair": k, "count": v}
             for k, v in pairs.most_common(top_n) if v >= 3]
    if not items:
        return {}
    # 键名不能叫 items（Jinja2 会解析成 dict 方法）。第三次踩了，改名 top。
    return {
        "top": items,
        "total_kinds": total_pairs,
        "once": once,
        "vocab_size": len(vocab),
        "note": (f"用左右邻字熵发现 {len(vocab):,} 个术语（无领域词表）；"
                 f"共 {total_pairs:,} 种词对，其中 {once:,} 种只出现一次"
                 f"（{once / total_pairs * 100:.0f}%）—— 组合整体较分散"),
    }


# ---------------------------------------------------------------- 按项目类别分组

def by_type_profile(rs, type_col: str, text_col: str, disc_col: str = "",
                    top_words: int = 10) -> list[dict]:
    """按项目类别（重点/一般/青年/西部…）分别看研究取向。

    ## 为什么必须分组

    全名单合起来看热词，会被数量最多的那一类主导：
    一般项目占 89%，全名单的"热词"其实就是"一般项目的热词"。
    **重点项目的取向、青年项目的取向会被平均数抹掉。**

    参考文章第五、六节专门做这个，结论是：
    重点项目偏"心理/神经/临床"、青年项目偏"认知/多模态"、
    西部项目偏"方言/语言接触" —— 这些差异在合并统计里一个都看不见。

    ## 判据

    类别计数始终保留（后期资助只有 6 项也要出现在结构里）。
    少于 10 项时不算该类热词，避免把偶发题名当成取向。
    """
    rows = list(getattr(rs, "rows", []) or [])
    cols = getattr(rs, "columns", []) or []
    if not rows or type_col not in cols or text_col not in cols:
        return []

    buckets: dict[str, list] = {}
    for r in rows:
        ty = str(r.get(type_col, "")).strip()
        if ty:
            buckets.setdefault(ty, []).append(r)

    out = []
    for ty, rs_rows in sorted(buckets.items(), key=lambda kv: -len(kv[1])):
        small = len(rs_rows) < 10
        words: list[dict] = []
        if not small:
            cnt: Counter = Counter()
            for r in rs_rows:
                for w in _phrases(str(r.get(text_col, ""))):
                    cnt[w] += 1
            # 小类（如青年项目 14 项）短语很难达到 ≥3；降到 2，仍不够再回退名词频次。
            min_c = 3 if len(rs_rows) >= 40 else 2
            words = [{"word": w, "count": c}
                     for w, c in cnt.most_common(top_words) if c >= min_c]
            if not words:
                tok: Counter = Counter()
                for r in rs_rows:
                    for w in _tokenize(str(r.get(text_col, ""))):
                        tok[w] += 1
                words = [{"word": w, "count": c}
                         for w, c in tok.most_common(top_words) if c >= min_c]
        discs = Counter()
        if disc_col and disc_col in cols:
            for r in rs_rows:
                d = str(r.get(disc_col, "")).strip()
                if d:
                    discs[d] += 1
        out.append({
            "type": ty,
            "count": len(rs_rows),
            "words": words,
            "discs": [{"disc": d, "count": c} for d, c in discs.most_common(5)],
            "small": small,
        })
    return out


# ---------------------------------------------------------------- 结论

def conclusions(ins: dict) -> list[dict]:
    """把各项数据里最值得说的一句话抽出来。

    ## 为什么要单独生成"结论"

    参考文章里每张图后面都跟着「数据发现 / 趋势判断 / 启示」三段。
    我们原来只有一句 claim（"管理学 313 项居首"），读者看完不知道该记住什么。

    这里不做语义推断（那是模型的事，也容易编），只做**跨维度比较**——
    每个结论都来自两个可复核的数字之间的关系：

        首位占多少 → 集中还是分散
        首位是第二位的几倍 → 有没有断层
        重点项目的占比 vs 一般的占比 → 结构差异
        特色词的 lift → 学科指纹有多强

    每条都带 `evidence`，写清是哪两个数比出来的。
    """
    out: list[dict] = []

    # ① 学科集中度
    dk = ins.get("disc_keywords") or []
    if len(dk) >= 3:
        total = sum(x["count"] for x in dk)
        top1, top5 = dk[0], dk[:5]
        share5 = sum(x["count"] for x in top5) / total * 100
        # **学科数 ≤5 时不要说"前 5 占 X%"** —— 那就是全部，是废话。
        # 实测经管类专项只有 3 个学科，写成"前 5 个学科合计 910 项，占 100.0%"。
        if len(dk) > 5:
            _tail = (f"前 5 个学科合计 {sum(x['count'] for x in top5):,} 项，"
                     f"占 {share5:.1f}%。"
                     + ("学科分布相对集中。" if share5 >= 50 else "学科分布较分散，没有绝对主导。"))
        else:
            _tail = (f"共 {len(dk)} 个学科；"
                     + (f"首位占 {top1['count'] / total * 100:.1f}%，相对集中。"
                        if top1["count"] / total >= 0.5 else "分布较均衡。"))
        out.append({
            "title": "学科结构",
            "text": (f"{top1['discipline']} 立项最多（{top1['count']:,} 项，"
                     f"占 {top1['count'] / total * 100:.1f}%）；" + _tail),
            "evidence": f"共 {len(dk)} 个学科、{total:,} 项",
        })

    # ② 单位集中度 + 重点/一般结构
    sc = ins.get("school") or {}
    if sc.get("top"):
        t1 = sc["top"][0]
        top10 = sum(x["count"] for x in sc["top"][:10])
        txt = (f"{t1['name']} 立项最多（{t1['count']} 项）；"
               f"前 10 个单位合计 {top10:,} 项，占 {top10 / sc['total'] * 100:.1f}%"
               f"（共 {sc['distinct']:,} 个单位）。")
        # 结构差异：首位单位的重点占比 vs 全体的重点占比
        labels = sc.get("type_labels") or []
        if labels and t1.get("by_type"):
            for b in t1["by_type"]:
                if "重点" in b["label"] and b["count"]:
                    # **累加的是「重点」这一类别的条数，不是单位的总条数。**
                    # 写成 `x["count"]` 会得到 total（因为每个单位都会遍历到一次
                    # "重点"这个 label），于是"全体平均"恒等于 100%。
                    all_key = sum(y["count"] for x in sc["all"]
                                  for y in (x.get("by_type") or [])
                                  if "重点" in y["label"])
                    if all_key:
                        own = b["count"] / t1["count"] * 100
                        avg = all_key / sc["total"] * 100
                        txt += (f" 它的重点项目中占 {own:.0f}%，"
                                f"{'高于' if own > avg else '低于'}全体平均（{avg:.0f}%）。")
                    break
        out.append({"title": "单位格局", "text": txt,
                    "evidence": f"按立项数排序，附属单位已合并"})

    # ③ 地域
    rg = ins.get("region") or {}
    if rg.get("regions") and len(rg["regions"]) >= 2:
        a, b = rg["regions"][0], rg["regions"][1]
        ratio = a["count"] / b["count"] if b["count"] else 0
        # 并列第一时说"1.0 倍"很怪，改成"并列"
        _rel = (f"与第二位 {b['region']}（{b['count']:,} 项）并列"
                if ratio < 1.05 else
                f"是第二位 {b['region']}（{b['count']:,} 项）的 {ratio:.1f} 倍")
        out.append({
            "title": "地域格局",
            "text": (f"{a['region']} 最多（{a['count']:,} 项），{_rel}；"
                     f"已识别 {rg.get('coverage')}% 的单位所在地。"),
            # 覆盖率 100% 时不要再写"0 项无法归属" —— 零值说明是废话。
            "evidence": (f"{rg.get('unknown', 0):,} 项因校名不含地名无法归属"
                         if rg.get("unknown") else
                         f"全部 {rg.get('total', 0):,} 项的单位所在地均已识别"),
        })

    # ④ 研究对象地域
    rr = ins.get("research_regions") or {}
    if rr.get("regions") and len(rr["regions"]) >= 2:
        a, b = rr["regions"][0], rr["regions"][1]
        out.append({
            "title": "研究关注的空间",
            "text": (f"{a['region']} 类课题最多（{a['count']:,} 项，占 {a['share']}%），"
                     f"其次是 {b['region']}（{b['count']:,} 项）。"
                     f"全部 {rr.get('hit_items', 0):,} 项课题名含地域词，"
                     f"占 {rr.get('hit_share')}%。"),
            "evidence": "从课题名称检索地域词，一项可命中多类",
        })

    # ⑤ 热点词
    ht = ins.get("hot") or {}
    if ht.get("top") and len(ht["top"]) >= 3:
        a, b = ht["top"][0], ht["top"][1]
        out.append({
            "title": "研究热点",
            "text": (f"「{a['word']}」出现最多（{a['count']} 项），"
                     f"其次是「{b['word']}」（{b['count']} 项）；"
                     f"前 5 个热词：" + "、".join(x["word"] for x in ht["top"][:5]) + "。"),
            "evidence": f"从课题名称提取短语，已剔除通用词与方法词，共 {ht.get('total', 0):,} 项",
        })

    # ⑥ 学科指纹（lift 最高的那个）
    best = None
    for d in dk:
        for s in (d.get("signature") or []):
            # **地名不是学科指纹。** 实测考古学的 lift 榜首是「河南」（×70.2），
            # 因为"河南"只出现在考古学课题里 —— 技术上对，但它说明的是
            # "考古学挖河南的多"，不是"考古学在研究什么"。
            # 机构名同理（"北大""复旦"）。这里用省级行政区名挡掉地名。
            if any(pv in s["word"] for pv in _PROVINCES):
                continue
            if best is None or s["lift"] > best[2]:
                best = (d["discipline"], s["word"], s["lift"], d["count"])
    if best:
        out.append({
            "title": "学科指纹",
            "text": (f"{best[0]} 最独特的词是「{best[1]}」—— 它在该学科的出现比例"
                     f"是全体平均的 {best[2]} 倍。这类词才是区分学科的标志，"
                     f"高频词（治理/创新/数字）各学科都有，区分不出来。"),
            "evidence": f"{best[0]} 共 {best[3]} 项；lift ≥ 1.5 且学科内 ≥5 次才计入",
        })
    rows = ins.get("by_type") or []
    if rows:
        total = sum(int(x.get("count") or 0) for x in rows)
        top = rows[0]
        share = (int(top.get("count") or 0) / total * 100) if total else 0
        text_bt = (f"{top.get('type')} 最多（{top.get('count', 0)} 项"
                   + (f"，占 {share:.1f}%" if total else "")
                   + f"）；共 {len(rows)} 种类别、{total} 项。")
        out.append({
            "title": "类别结构",
            "text": text_bt,
            "evidence": "按项目类别计数",
        })

    return out


# ---------------------------------------------------------------- 跨表合并

# 列角色 → 同义表头（长的在前，避免「单位」抢先匹配「依托单位」）。
_ROLE_SYNONYMS: dict[str, tuple[str, ...]] = {
    "unit": ("依托单位", "工作单位", "主管单位", "责任单位", "所在单位", "承担单位",
             "单位全称", "单位名称", "学校名称", "高校名称", "单位", "学校", "高校", "院校", "机构"),
    "type": ("项目类别", "项目类型", "资助类别", "资助类型", "类别", "级别", "类型"),
    "discipline": ("学科分类", "学科门类", "一级学科", "所在学科", "研究方向", "学科", "门类", "领域"),
    "title": ("项目名称", "课题名称", "课题题目", "题目", "名称", "课题", "题名"),
    "person": ("项目负责人", "负责人", "申请人", "主持人", "申报人"),
    "year": ("立项年度", "立项年份", "所属年度", "年份", "年度"),
    "seq": ("序号", "编号"),
}

ROSTER_AXES: tuple[str, ...] = (
    "school", "region", "hot", "by_type", "disc_keywords", "pairs", "policy_gap",
)

_SECTION_RE = re.compile(
    r"(重大招标项目|重点项目|一般项目|青年项目|重大项目|后期资助项目|后期资助|"
    r"思政专项|西部项目|自筹项目|委托项目|面上项目)"
)


def _role_of(col: str) -> str:
    c = re.sub(r"\s+", "", str(col or ""))
    c = re.sub(r"[（(].*?[)）]", "", c)
    best, best_n = "", 0
    for role, syns in _ROLE_SYNONYMS.items():
        for s in syns:
            if s in c and len(s) > best_n:
                best, best_n = role, len(s)
    return best


def _column_roles(columns, column_map: dict | None = None) -> dict[str, str]:
    """role → 原始列名。用户指定的列名优先于同义词。"""
    inv = {}
    for role, name in (column_map or {}).items():
        if isinstance(name, str) and name.strip():
            inv[name.strip()] = role
    out: dict[str, str] = {}
    for c in columns or []:
        if c in inv and inv[c] not in out:
            out[inv[c]] = c
            continue
        role = _role_of(c)
        if role and role not in out:
            out[role] = c
    return out


def _is_roster_fragment(rs) -> bool:
    """像立项名单的一张表：有题名，并且还有单位 / 类别 / 负责人 / 学科之一。"""
    if getattr(rs, "source", "") != "table":
        return False
    roles = _column_roles(getattr(rs, "columns", []) or [])
    if "title" not in roles:
        return False
    return bool({"unit", "type", "person", "discipline"} & set(roles))


def _section_label(*texts: str) -> str:
    for t in texts:
        m = _SECTION_RE.search(str(t or ""))
        if m:
            return m.group(1)
    return ""


def _canon_name(role: str, names: list[str], column_map: dict | None) -> str:
    forced = str((column_map or {}).get(role) or "").strip()
    if forced and forced in names:
        return forced
    cnt = Counter(names)
    return sorted(cnt, key=lambda n: (cnt[n], len(n)), reverse=True)[0]


def _merge_roster_group(group: list, column_map: dict | None = None):
    """把表头相近的多张名单对齐成一张记录集。"""
    from ..planner.records import RecordSet, _profile

    role_names: dict[str, list[str]] = {}
    for rs in group:
        for role, col in _column_roles(rs.columns, column_map).items():
            role_names.setdefault(role, []).append(col)
    # 类别列：表里没有、但章节标题里有「重大/重点/一般/青年」时补一列。
    labels = [_section_label(getattr(rs, "name", ""), getattr(rs, "note", "")) for rs in group]
    if any(labels) and "type" not in role_names:
        role_names["type"] = ["项目类别"]
    canon = {role: _canon_name(role, names, column_map) for role, names in role_names.items()}
    # 列顺序：序号、类别、学科、题名、负责人、单位，其余角色在后
    order = [r for r in ("seq", "type", "discipline", "title", "person", "unit") if r in canon]
    columns = [canon[r] for r in order]
    rows: list[dict] = []
    seen: set[tuple] = set()
    for rs, section in zip(group, labels):
        roles = _column_roles(rs.columns, column_map)
        for raw in rs.rows or []:
            rec = {}
            for role in order:
                src = roles.get(role, "")
                val = str(raw.get(src, "")).strip() if src and src in (raw or {}) else ""
                if role == "type" and not val:
                    val = section
                rec[canon[role]] = val
            title = rec.get(canon.get("title", ""), "").strip()
            if not title or title in ("项目名称", "课题名称", "名称", "题目", "课题"):
                continue
            key = tuple(rec.get(c, "") for c in columns)
            if key in seen:
                continue
            seen.add(key)
            rows.append(rec)
    name = "名单（合并）"
    note = (f"由 {len(group)} 张表头相近的名单表合并，共 {len(rows)} 条；"
            "列名按角色对齐（单位/学科/题名/类别），章节标题中的重大/重点/一般/青年已写入类别列")
    merged = RecordSet(name=name, source="table", columns=columns, rows=rows, note=note)
    _profile(merged)
    return merged


def merge_roster_recordsets(recordsets, column_map: dict | None = None) -> list:
    """把同一份立项名单被切成的多张表合成一张，其它记录集原样保留。

    只合并「题名 + 单位/类别/负责人/学科」这种名单碎片。财报里的多张表
    表头角色对不上，不会被折进同一张名单。
    """
    frags = [rs for rs in (recordsets or []) if _is_roster_fragment(rs)]
    if len(frags) < 2:
        return list(recordsets or [])
    groups: list[list] = []
    for rs in frags:
        roles = set(_column_roles(rs.columns, column_map))
        placed = False
        for g in groups:
            base = set(_column_roles(g[0].columns, column_map))
            inter = roles & base
            union = roles | base
            if "title" in inter and (len(inter) >= 3 or len(inter) / max(1, len(union)) >= 0.5):
                g.append(rs)
                placed = True
                break
        if not placed:
            groups.append([rs])
    consumed: set[int] = set()
    merged_sets = []
    for g in groups:
        if len(g) < 2:
            continue
        merged_sets.append(_merge_roster_group(g, column_map))
        consumed.update(id(rs) for rs in g)
    if not merged_sets:
        return list(recordsets or [])
    rest = [rs for rs in recordsets if id(rs) not in consumed]
    return merged_sets + rest


def _looks_like_roster_columns(rs) -> bool:
    """列名像立项名单（单位 + 题目/类别/学科），即使只有几行也该进专项分析。"""
    cols = [str(c) for c in (getattr(rs, "columns", []) or [])]
    has_unit = any(any(k in c for k in ("单位", "学校", "高校", "院校", "机构", "学院")) for c in cols)
    has_title = any(any(k in c for k in ("名称", "题目", "课题", "项目", "题名")) for c in cols)
    has_type = any(any(k in c for k in ("类别", "类型", "级别", "学科", "门类", "方向", "资助")) for c in cols)
    return has_unit and (has_title or has_type)


def _reject_short_roster(rs) -> bool:
    """过短或更像数值台账的表不进名单模式。有单位+题目/类别列的名单，即使 1 行也放行。"""
    n = len(getattr(rs, "rows", []) or [])
    if n < 1:
        return True
    if _looks_like_roster_columns(rs):
        return False
    if n < 3:
        return True
    if n >= 25:
        return False
    if n < 10:
        return True
    types = getattr(rs, "types", {}) or {}
    return any(types.get(c) == "numeric" for c in getattr(rs, "columns", []) or [])


def select_roster_recordset(recordsets):
    """挑出已经合并好的那张名单表。没有名单结构就返回 None。"""
    frags = [rs for rs in (recordsets or []) if _is_roster_fragment(rs)]
    if not frags:
        return None
    rs = max(frags, key=lambda r: len(getattr(r, "rows", []) or []))
    if _reject_short_roster(rs):
        return None
    return rs


def _want(intent, axis: str) -> bool:
    """intent 省略 = 全部轴；显式列表 = 只算点名的轴。"""
    if intent is None:
        return True
    return axis in set(intent)


# ---------------------------------------------------------------- 统一入口

def build_roster_insights(rs, recordsets, cfg=None, intent=None, column_map=None) -> dict:
    """名单专项分析。

    多页 PDF 会抽出很多张表头相近的表。先按列角色合并成一张逻辑名单，
    再算用户点名的轴（省略 intent 时维持原先的全部轴）。
    """
    column_map = column_map or {}
    recordsets = merge_roster_recordsets(list(recordsets or []), column_map=column_map)
    tables = [r for r in recordsets if _is_roster_fragment(r)]
    if len(tables) > 1:
        rs = _merge_roster_group(tables, column_map)
    elif len(tables) == 1:
        rs = tables[0]
    else:
        return {}
    if _reject_short_roster(rs):
        return {}
    rows = list(getattr(rs, "rows", []) or [])

    cols = list(getattr(rs, "columns", []) or [])
    types = getattr(rs, "types", {}) or {}
    roles = _column_roles(cols, column_map)

    def _pick(cands: tuple[str, ...], kinds: tuple[str, ...]) -> str:
        for c in cols:
            if any(k in c for k in cands) and types.get(c) in kinds:
                return c
        # 类型画像没标上时，列名对得上也用（合并后的短表、或全是文本的名单）
        for c in cols:
            if any(k in c for k in cands):
                return c
        return ""

    def _override(key: str, role: str, auto: str) -> str:
        name = str(column_map.get(key) or "").strip()
        if name and name in cols:
            return name
        if role and roles.get(role) in cols:
            return roles[role]
        return auto

    unit_col = _override("unit", "unit", _pick(("单位", "学校", "高校", "院校", "机构"), ("category", "id")))
    type_col = _override("type", "type", _pick(("项目类别", "项目类型", "类别", "级别"), ("category", "id")))
    disc_col = _override("discipline", "discipline", _pick(("学科", "门类", "领域"), ("category", "id")))
    title_col = _override("title", "title", _pick(("名称", "题目", "课题", "项目"), ("id", "category")))
    if not title_col:
        for c in cols:
            vals = [str(r.get(c, "")).strip() for r in rows]
            vals = [v for v in vals if v]
            if len(vals) >= 10 and sorted(len(v) for v in vals)[len(vals) // 2] > 8:
                title_col = c
                break
    year_col = _override("year", "year", _pick(("立项年度", "立项年份", "所属年度", "年份", "年度"), ("category", "id", "numeric")))
    if not year_col:
        from .roster_business import infer_year_column
        year_col = infer_year_column(cols, rows)
    person_col = _override("person", "person", _pick(("负责人", "申请人", "主持人", "申报人"), ("category", "id")))

    out: dict = {"active": True}
    if _want(intent, "school") and unit_col:
        out["school"] = school_ranking(rs, unit_col, type_col=type_col)
        try:
            units = [_merge_affiliates(str(r.get(unit_col, "")).strip()) for r in rows]
            expand_univ_table(units, cfg)
        except Exception:
            pass
    if _want(intent, "region") and unit_col:
        if "school" not in out:
            # 地域依赖单位列，但用户没要学校排名时也要先补省份表
            try:
                units = [_merge_affiliates(str(r.get(unit_col, "")).strip()) for r in rows]
                expand_univ_table(units, cfg)
            except Exception:
                pass
        out["region"] = region_distribution(rs, unit_col)
    if title_col and _want(intent, "hot"):
        out["hot"] = hot_words(rs, title_col, cfg=cfg)
    if title_col and _want(intent, "region"):
        out["research_regions"] = research_regions(rs, title_col)
    if title_col and _want(intent, "pairs"):
        out["pairs"] = word_pairs(rs, title_col, cfg=cfg)
    if title_col and type_col and _want(intent, "by_type"):
        out["by_type"] = by_type_profile(rs, type_col, title_col, disc_col if disc_col else "")
    if title_col and _want(intent, "policy_gap"):
        from .policy_gap import policy_gap

        out["policy_gap"] = policy_gap(rs, title_col)
    if title_col and disc_col and _want(intent, "disc_keywords"):
        out["disc_keywords"] = discipline_keywords(rs, disc_col, title_col)
    if year_col:
        from .roster_business import year_profile
        profile = year_profile(rs, year_col)
        if profile:
            out["year"] = profile
    out["n_items"] = len(rows)
    out["short_roster"] = len(rows) <= 2
    if rows:
        first = rows[0]
        out["specimen"] = {
            "title": str(first.get(title_col, "")).strip() if title_col else "",
            "unit": _merge_affiliates(str(first.get(unit_col, "")).strip()) if unit_col else "",
            "type": str(first.get(type_col, "")).strip() if type_col else "",
            "discipline": str(first.get(disc_col, "")).strip() if disc_col else "",
            "person": str(first.get(person_col, "")).strip() if person_col else "",
        }
        out["examples"] = _example_projects(rows, unit_col, title_col, out)
    if any(k in out for k in ROSTER_AXES) or out.get("year") or out.get("specimen"):
        out["conclusions"] = conclusions(out) if any(k in out for k in ROSTER_AXES) else []
        from .roster_business import apply_business_spine
        out = apply_business_spine(out)
    out["source_cols"] = {
        "unit": unit_col, "title": title_col,
        "type": type_col, "discipline": disc_col,
        "year": year_col, "person": person_col,
    }
    return out


def _example_projects(rows, unit_col: str, title_col: str, roster: dict, limit: int = 3) -> list[dict]:
    """从名单原行走出几条可核对的课题，不编造标题。"""
    if not title_col:
        return []
    examples: list[dict] = []
    seen: set[str] = set()

    def add(row, theme: str = "") -> None:
        title = str(row.get(title_col, "")).strip()
        if not title or title in seen:
            return
        seen.add(title)
        unit = _merge_affiliates(str(row.get(unit_col, "")).strip()) if unit_col else ""
        examples.append({"title": title, "unit": unit, "theme": theme})

    top_school = ((roster.get("school") or {}).get("top") or [{}])[0].get("name")
    if top_school and unit_col:
        for row in rows:
            name = _merge_affiliates(str(row.get(unit_col, "")).strip())
            if name == top_school:
                add(row, "立项较多的单位")
                if len(examples) >= 2:
                    break
    hot = ((roster.get("hot") or {}).get("top") or [{}])[0].get("word")
    if hot:
        for row in rows:
            if hot in str(row.get(title_col, "")):
                add(row, hot)
                break
    return examples[:limit]


_FOCUS_NOISE = {
    "结论先回答", "哪些学校", "哪几所高校", "哪几所", "相关主题",
    "项目更多", "重点看", "少谈经费", "请画", "能否分出", "分出强弱",
    "强弱", "高校", "学校", "项目", "主题", "研究", "分析", "报告",
    "结论", "先回答", "更多", "最多", "先看", "再看", "是否集中",
    "是否均衡", "地域是否均衡", "饼图", "折线图", "词云", "纵向柱状图",
}


def _theme_phrases_from_titles(brief: str, titles: list[str], min_len: int = 4) -> list[str]:
    """从题名里找出也出现在用户原话中的片段，不依赖热点词章节是否展示。"""
    brief = brief or ""
    found: list[str] = []
    for title in titles:
        text = str(title or "").strip()
        if not text:
            continue
        best = ""
        n = len(text)
        for i in range(n):
            if i + min_len > n:
                break
            for j in range(n, i + min_len - 1, -1):
                frag = text[i:j]
                if frag not in brief or len(frag) <= len(best):
                    continue
                if frag in _FOCUS_NOISE or _blocked_hot(frag):
                    continue
                if not any(('一' <= ch <= '鿿') or (ch.isascii() and ch.isalpha()) for ch in frag):
                    continue
                best = frag
                break
        if best and best not in found:
            found.append(best)
    return found


def _cluster_theme_terms(terms: list[str]) -> list[tuple[str, list[str]]]:
    """重叠短语归为一组：展示用最长的，检索用组内全部（便于覆盖「相关主题」）。"""
    terms = [t for t in terms if t]
    used = [False] * len(terms)
    clusters: list[tuple[str, list[str]]] = []
    order = sorted(range(len(terms)), key=lambda i: len(terms[i]), reverse=True)
    for i in order:
        if used[i]:
            continue
        group = [terms[i]]
        used[i] = True
        for j in order:
            if used[j]:
                continue
            a, b = terms[i], terms[j]
            if a in b or b in a:
                group.append(terms[j])
                used[j] = True
        clusters.append((max(group, key=len), group))
    return clusters


def attach_reader_focus(roster: dict, recordsets, brief: str,
                        column_map: dict | None = None) -> dict:
    """按用户原话补上可回答该问题的交叉数字，并写入「读者关注」结论。"""
    if not isinstance(roster, dict) or not roster:
        return roster
    text = (brief or "").strip()
    if not text:
        return roster
    roster = dict(roster)
    roster["user_brief"] = text[:1000]
    roster["focus_adjusted"] = True
    terms: list[str] = []
    hot = [x.get("word") for x in ((roster.get("hot") or {}).get("top") or []) if x.get("word")]
    types = [x.get("type") for x in (roster.get("by_type") or []) if x.get("type")]
    for word in sorted([w for w in hot + types if w], key=len, reverse=True):
        if word in text and word not in terms:
            terms.append(word)

    recordsets = merge_roster_recordsets(list(recordsets or []), column_map=column_map or {})
    rs = select_roster_recordset(recordsets)
    if rs is None:
        return roster
    cols = list(getattr(rs, "columns", []) or [])
    rows = list(getattr(rs, "rows", []) or [])
    src = roster.get("source_cols") or {}
    unit_col = src.get("unit") or next((c for c in cols if any(k in c for k in ("单位", "学校", "高校", "院校"))), "")
    title_col = src.get("title") or (roster.get("hot") or {}).get("source_col") or next(
        (c for c in cols if any(k in c for k in ("名称", "题目", "课题"))), "")
    type_col = src.get("type") or next((c for c in cols if ("类别" in c or "类型" in c)), "")
    if type_col:
        raw_types = {str(r.get(type_col, "")).strip() for r in rows if str(r.get(type_col, "")).strip()}
        types = list(dict.fromkeys(list(types) + sorted(raw_types)))
    type_names = set(types)
    titles = [str(r.get(title_col, "")) for r in rows] if title_col else []
    for phrase in _theme_phrases_from_titles(text, titles):
        if phrase not in terms:
            terms.append(phrase)
    if not terms:
        return roster
    facts = []
    for display, search_terms in _cluster_theme_terms(terms):
        search_set = set(search_terms)
        if display in type_names and type_col and search_set <= type_names:
            matching = [r for r in rows if str(r.get(type_col, "")).strip() in search_set]
            kind = "type"
        elif title_col:
            matching = [r for r in rows if any(term in str(r.get(title_col, "")) for term in search_terms)]
            kind = "title"
        else:
            continue
        if not matching:
            continue
        term = display
        sc_cnt = Counter()
        rg_cnt = Counter()
        for row in matching:
            if unit_col:
                name = _merge_affiliates(str(row.get(unit_col, "")).strip())
                if name:
                    sc_cnt[name] += 1
                    prov = _province_of(name)
                    if prov:
                        rg_cnt[prov] += 1
        facts.append({
            "term": term,
            "kind": kind,
            "total": len(matching),
            "schools": [{"name": n, "count": c} for n, c in sc_cnt.most_common(8)],
            "regions": [{"region": n, "count": c} for n, c in rg_cnt.most_common(8)],
        })
    if not facts:
        return roster
    roster["focus_facts"] = facts
    lines = []
    for fact in facts:
        if fact["schools"]:
            top = "、".join(f"{s['name']} {s['count']} 项" for s in fact["schools"][:3])
            lines.append(f"与「{fact['term']}」相关的有 {fact['total']} 项，较多的单位是{top}。")
        else:
            lines.append(f"与「{fact['term']}」相关的有 {fact['total']} 项。")
        regions = fact.get("regions") or []
        low_info = roster.get("low_info_axes") or {}
        if regions and "region" not in low_info:
            total_rg = sum(int(r.get("count") or 0) for r in regions)
            top_share = (int(regions[0].get("count") or 0) / total_rg) if total_rg else 1
            if len(regions) >= 2 and top_share < 0.90:
                rtop = "、".join(f"{r['region']} {r['count']} 项" for r in regions[:3])
                lines.append(f"按省份看，{rtop}。")
    cons = [c for c in (roster.get("conclusions") or []) if c.get("title") != "读者关注"]
    cons.insert(0, {
        "title": "读者关注",
        "text": "".join(lines),
        "evidence": "按用户关注从名单交叉统计",
    })
    roster["conclusions"] = cons
    return roster

