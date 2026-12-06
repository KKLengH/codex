"""解读文案：把统计结果翻译成人话，报告每个模块配一句结论。"""

from __future__ import annotations

import re

from ..models import DocumentModel


def _fmt_chars(n: int) -> str:
    if n >= 10000:
        return f"{n / 10000:.1f} 万字"
    if n >= 1000:
        return f"{n / 1000:.1f} 千字"
    return f"{n} 字"


def _fmt_value(v: float, unit: str) -> str:
    """把 2180537149.98 元写成 `21.8 亿元`。读报告的人不想数零。

    两个坑都踩过：
      · `{v:g}` 对大数会输出科学计数法（`1e+06 人次`）—— 必须用千分位；
      · `单位` 列的值是**量纲名**（`人数(人)`、`件数(件)`），直接拼在数字后面
        会变成「总人口 180000 人数(人)」。要取括号里的那部分。
    """
    u = (unit or "").strip()
    m = re.fullmatch(r".*?[（(]([^）)]{1,4})[）)]", u)
    if m:
        u = m.group(1)
    # 「金额」是货币类的**量纲名**（`UNIT_METRIC` 里 元/万元/亿元 都归到它），
    # 不是单位本身。不排除的话 `21019900000000 金额` 会原样打出来 ——
    # 读者得自己数 14 个零。
    if u and u not in ("元", "人民币", "金额", "经费", "美元", "港元", "欧元", "日元"):
        return f"{v:,.0f} {u}" if abs(v) >= 1e4 else f"{v:g} {u}"
    if not u:
        # **没有单位就不许猜单位。** 早期这里把无单位数值一律当"元"，
        # 于是 `国内 98230.15`（原表单位是万元）被写成「国内 9.82 万元」——
        # **少了一万倍，而读者完全看不出来**（数是对的、量级错了，比漏抽更隐蔽）。
        # 宁可给一个不带单位的数，让读者回原表看单位。
        return f"{v:,.2f}" if abs(v) % 1 else f"{v:,.0f}"
    a = abs(v)
    # 万亿也要单列一级：`210199.00 亿元` 其实是 21 万亿，
    # 让读者自己去数位数就失去意义了。
    if a >= 1e12:
        return f"{v / 1e12:.2f} 万亿元"
    if a >= 1e8:
        return f"{v / 1e8:.2f} 亿元"
    if a >= 1e4:
        return f"{v / 1e4:.2f} 万元"
    return f"{v:g}"


def _key_facts(recordsets, limit: int = 4) -> list[str]:
    """从抽到的事实里挑**最值得先说**的几条，拼成"这份文档的核心数据"。

    为什么需要：原来的 `overview` 只写"全文约 884 字，含 33 个段落、43 个句子"——
    那是**文本统计**，不是内容摘要。用户想知道"这份国债通知说了什么"，
    得到的却是字数和阅读时长。报告的第一屏不该是废话。

    判据（都是可复核的，不做语义判断）：

      ① 只取有单位的数值（裸数字多半是编号、序号）；
      ② 按**量级**排序（亿元 > 万元 > 元），大数先出现；
      ③ 同一主体只取一条（否则"营业收入"会占满四个名额）；
      ④ 跳过「（未指明）」和纯比例（占比 3% 不如 550 亿元值得先说）。
    """
    cands: list[tuple[float, str]] = []
    seen: set[str] = set()
    # 这些词开头的"主体"不是业务对象，取出来的数没有意义：
    #   `股票简称 30.09 万元`（把股票代码当金额）
    #   `属于增值税法实施条例第二 12`（"第二条"的"二"被当中文数字）
    _SKIP_LABEL = ("代码", "简称", "编号", "序号", "日期", "时间", "电话", "传真",
                   "邮编", "页码", "第")
    for rs in recordsets or []:
        if getattr(rs, "source", "") not in ("triples", "table"):
            continue
        num_cols = [c for c in rs.columns if rs.types.get(c) == "numeric"]
        if not num_cols:
            continue
        # 主体列：优先叫「主体/项目/名称/类别」的，否则第一列。
        # **不能直接退到第一列**：名单型表格的第一列通常是「序号」，
        # 于是首屏会出现「2 2400 万元、9 1890 万元」—— 序号被当成了主体名，
        # 读者完全不知道这是什么。所以先找名称类列，再退到第一个非标识列。
        label = next((c for c in rs.columns
                      if c in ("主体", "项目", "名称", "类别", "科目")), "")
        if not label:
            label = next((c for c in rs.columns
                          if re.search(r"(名称|项目|类别|科目|主体|单位|地区|城市|区县)$", c)), "")
        if not label:
            label = next((c for c in rs.columns if rs.types.get(c) != "id"),
                         rs.columns[0] if rs.columns else "")
        for col in num_cols[:2]:
            # 比例类不作为"核心数据"：占比 3% 不如 550 亿元值得先说
            if "%" in col or "占比" in col or "比例" in col:
                continue
            munit = re.search(r"[（(]([^）)]{1,6})[）)]", col)
            u = munit.group(1) if munit else ""
            # **每个数值列取前 3 条**，不是只取最大的一条：
            # 国债通知里 8 条事实全在同一个"金额"列，只取 1 条就只剩 600 亿，
            # 期限、招标日这些同样关键的信息全丢了。
            col_items: list[tuple[float, str]] = []
            for row in rs.rows:
                try:
                    v = float(row.get(col, ""))
                except (TypeError, ValueError):
                    continue
                lab = str(row.get(label, "")).strip()
                if not lab or lab.startswith("（未指明）") or len(lab) > 18:
                    continue
                # 纯数字的"主体"是序号 / 编号，不是名字（`2 2400 万元` 没有意义）
                if re.fullmatch(r"\d+(?:\.\d+)?", lab):
                    continue
                if any(lab.startswith(k) for k in _SKIP_LABEL) or lab in seen:
                    continue
                # 以年份开头的"主体"是时间状语被当成了对象：
                # `2025年全国政府采购规模 2025` —— 后半句的 2025 是年份，不是金额。
                if re.match(r"^(19|20)\d{2}\s*年", lab):
                    continue
                # **单位优先取行内的「单位」列**（triples 通道有这一列）。
                # 只看列名括号是不够的：`莫高窟 100 万人次` 的列名没有单位，
                # 于是被当成"元"格式化成「莫高窟 100.00 万元」——
                # 一个旅游景点被写成 100 万元，比不显示更糟。
                row_unit = str(row.get("单位", "")).strip() if "单位" in rs.columns else ""
                uu = row_unit or u
                # 单位可能是量纲名（`期数(期)`、`人数(人)`），先取括号里的部分再判断，
                # 否则 `关于2026年记账式贴现 69 期数(期)` 这类编号躲过下面的过滤。
                _m = re.fullmatch(r".*?[（(]([^）)]{1,4})[）)]", uu)
                u_norm = _m.group(1) if _m else uu
                # **条款号 / 期次号不是业务数据**：`属于增值税法实施条例第二 12 条`、
                # `关于2026年记账式贴现 69 期` —— 这些是编号，说出来毫无信息量。
                if u_norm in ("条", "款", "章", "节", "期", "届", "号", "级") and abs(v) < 1000:
                    continue
                # 无单位的小整数多半是序号 / 条款号，不是业务数据
                if not uu and abs(v) < 100:
                    continue
                if abs(v) < 1e-6:
                    continue
                col_items.append((abs(v), f"{lab} {_fmt_value(v, uu)}"))
            col_items.sort(key=lambda x: -x[0])
            for _, s in col_items[:3]:
                cands.append((0.0, s))
    # 去重（同一句可能来自不同列），保留前 limit 条
    out: list[str] = []
    for _, s in cands:
        if s in out:
            continue
        out.append(s)
        if len(out) >= limit:
            break
    return out


def build_insights(model: DocumentModel, result: dict,
                   recordsets=None) -> dict:
    ins: dict[str, str] = {}
    stats = result.get("overview") or {}

    # **先给内容，再给统计。** 用户打开报告想知道的是"这份文档说了什么"，
    # 不是"这份文档有多长"。所以 overview 以关键数据开头，字数信息降到最后。
    facts = _key_facts(recordsets)
    parts: list[str] = []
    if facts:
        parts.append("核心数据：" + "、".join(facts) + "。")
    kws0 = (result.get("keywords") or {}).get("top") or []
    if kws0:
        parts.append("高频词：" + "、".join(k["word"] for k in kws0[:5]) + "。")
    ts = result.get("table_stats") or {}
    if ts:
        # **表格型文档不说"多少字、读几分钟"**：那是把表格行拼成文本后算的，
        # 读者要知道的是"几张表、多少条记录"。
        # 用语跟着来源走：Excel 是"工作表"，CSV 是"文件"
        parts.append(
            f"{ts.get('sheets', 0)} {ts.get('unit', '张')}{ts.get('kind', '工作表')}、"
            f"{ts.get('tables', 0)} 张表、{ts.get('rows', 0)} 条记录、"
            f"{ts.get('fields', 0)} 个字段。"
        )
    elif stats:
        parts.append(
            f"全文 {_fmt_chars(stats['char_total'])}、{stats['sentences']} 句，"
            f"预计阅读 {stats['reading_minutes']} 分钟。"
        )
    if parts:
        ins["overview"] = "".join(parts)

    chapters = (result.get("doc") or {}).get("chapters") or []
    if chapters:
        top = max(chapters, key=lambda c: c["chars"])
        ins["structure"] = (
            f"文档分为 {len(chapters)} 个章节，篇幅最重的是「{top['title'][:24]}」，"
            f"占全文 {top['percent']}%。"
        )
    else:
        ins["structure"] = "未在文档中识别到标题层级，按连续正文处理。"

    kws = (result.get("keywords") or {}).get("top") or []
    if kws:
        names = "、".join(f"「{k['word']}」" for k in kws[:4])
        ins["keywords"] = f"高频词集中在 {names}，它们基本勾勒出了文档的主线内容。"

    phrases = (result.get("phrases") or {}).get("top") or []
    if phrases:
        ins["phrases"] = (
            f"剔除停用词后共得到 {len(phrases)} 个高频短语，"
            f"其中「{phrases[0]['phrase']}」出现 {phrases[0]['count']} 次。"
        )

    topics = (result.get("topics") or {}).get("topics") or []
    if topics:
        ins["topics"] = (
            f"按关键词共现可归为 {len(topics)} 个主题，占比最高的是「{topics[0]['name']}」"
            f"（{topics[0]['percent']}%）。"
        )

    read = result.get("readability") or {}
    if read:
        level = "易读" if read["index"] >= 75 else ("中等" if read["index"] >= 55 else "偏难")
        ins["readability"] = (
            f"平均句长 {read['avg']} 字，最长句 {read['max']} 字，"
            f"可读性 {read['index']} 分（{level}）。"
        )

    sent = (result.get("sentiment") or {}).get("overall") or {}
    if sent:
        ins["sentiment"] = (
            f"整体语气为「{sent['label']}」（情感分 {sent['score']}），"
            f"正面句占 {sent['pos_ratio'] * 100:.0f}%、负面句占 {sent['neg_ratio'] * 100:.0f}%。"
        )

    ents = result.get("entities") or {}
    counts = ents.get("counts") or {}
    if counts:
        ins["entities"] = (
            f"识别到 {counts.get('persons', 0)} 个人物、{counts.get('orgs', 0)} 个机构、"
            f"{counts.get('places', 0)} 个地名、{counts.get('times', 0)} 个时间表达、"
            f"{counts.get('amounts', 0)} 处金额或比例。"
        )

    tl = result.get("timeline") or {}
    if tl.get("events"):
        ev = tl["events"]
        ins["timeline"] = (
            f"正文含 {tl.get('total', 0)} 处时间标记，可梳理出 {len(ev)} 个节点，"
            f"从「{ev[0]['time']}」到「{ev[-1]['time']}」。"
        )
    else:
        ins["timeline"] = "正文中时间表达较少，未形成可梳理的事件脉络。"

    return ins
