"""分析管线：编排各分析模块，任一模块失败只降级对应区块。"""

from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import Path

from .analyzers import (
    basic_stats,
    build_timeline,
    extract_entities,
    key_phrases,
    keywords_and_cloud,
    llm_summary,
    narrate_findings,
    readability,
    sentiment_analysis,
    topic_distribution,
)
from .analyzers.insights import build_insights
from .config import Config
from .extractors import extract_file
from .models import DocumentModel
from .nlp.segment import split_sentences
from .nlp.tokenizer import tokenize
from .planner import build_chart_plan, build_recordsets

_CHART_LABELS = {
    "heatmap": "热力图", "donut": "饼图", "line": "折线图",
    "bar-v": "纵向柱状图", "bar-h": "横向柱状图", "bar": "柱状图",
    "wordcloud": "词云",
}
_CHART_APPLIED = {
    "heatmap": "图：热力图", "donut": "图：饼/环形图", "line": "图：折线图",
    "bar-v": "图：纵向柱状图", "bar-h": "图：横向柱状图", "bar": "图：柱状图",
    "wordcloud": "图：词云",
}


def _note_missing_wanted_charts(ro: dict, missing: list[str]) -> None:
    """用户点名的图如果实际没画出来，就从「已执行」里拿掉，并写明缺数据。"""
    if not isinstance(ro, dict):
        return
    miss = [m for m in (missing or []) if m]
    if not miss:
        return
    drop = {_CHART_APPLIED[m] for m in miss if m in _CHART_APPLIED}
    applied = [x for x in (ro.get("brief_applied") or []) if x not in drop]
    ro["brief_applied"] = applied
    msg = "当前名单缺少生成以下指定图的数据：" + "、".join(
        _CHART_LABELS.get(m, m) for m in miss
    )
    un = list(ro.get("brief_unapplied") or [])
    if msg not in un:
        un.append(msg)
    ro["brief_unapplied"] = un


MODULE_LABELS = {
    "overview": "基础统计",
    "keywords": "关键词与词云",
    "phrases": "关键短语",
    "topics": "主题分布",
    "readability": "句长与可读性",
    "sentiment": "情感与语气",
    "entities": "关键实体",
    "timeline": "时间线",
    "llm": "大模型摘要",
    "chartplan": "自动发现的图表视角",
}


def _run(errors: list[dict], name: str, fn, *args, default=None):
    try:
        return fn(*args)
    except Exception as exc:  # 单模块失败不影响整份报告
        errors.append({"module": MODULE_LABELS.get(name, name), "error": str(exc)})
        return default if default is not None else {}


def _chapter_stats(model: DocumentModel) -> list[dict]:
    rows = []
    total = max(1, len(model.text()))
    for title, text in model.chapter_texts():
        rows.append(
            {
                "title": title[:40] or "未命名",
                "chars": len(text),
                "percent": round(len(text) / total * 100, 2),
            }
        )
    return rows


def _excerpts(model: DocumentModel, keywords: dict, limit: int = 5) -> list[dict]:
    """挑出信息密度最高的句子作为摘录：含高频词越多、长度适中越优先。"""
    kws = (keywords or {}).get("top") or []
    weight = {k["word"]: k["score"] for k in kws[:30]}
    if not weight:
        return []
    scored = []
    for chapter_title, text in model.chapter_texts():
        for sent in split_sentences(text):
            if not (25 <= len(sent) <= 200):
                continue
            toks = tokenize(sent)
            s = sum(weight.get(t, 0) for t in set(toks))
            if s > 0:
                scored.append({"text": sent, "score": round(s, 3), "chapter": chapter_title[:30]})
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:limit]


def analyze(model: DocumentModel, cfg: Config | None = None,
            report_options: dict | None = None, progress=None) -> dict:
    cfg = cfg or Config.load()
    started = time.perf_counter()
    errors: list[dict] = []

    def _tick(stage: str, label: str, percent: int, detail: str = "") -> None:
        if not callable(progress):
            return
        try:
            progress({
                "stage": stage,
                "label": label,
                "percent": int(percent),
                "detail": detail or "",
            })
        except Exception:
            pass
    # **审计计数器必须在这里初始化**。`_from_sentences` 用
    # `audit = getattr(cfg, "llm_audit", None)` 取它，不初始化就是 None，
    # 于是模型调了也一条统计都记不下来 —— 实测 `llm_audit` 返回空字典，
    # 排查"模型到底跑没跑"只能靠猜。与 `_from_sentences` 的
    # `except Exception: extract_added = 0` 是同一类问题：静默失败。
    cfg.llm_audit = {}

    text = model.text()
    if len(text) > cfg.max_chars:
        text = text[: cfg.max_chars]
        model.warnings.append(f"正文超过 {cfg.max_chars} 字符，仅分析前 {cfg.max_chars} 字符")

    _tick("stats", "统计基础指标", 16)
    overview = _run(errors, "overview", basic_stats, model, default={})
    keywords = _run(errors, "keywords", keywords_and_cloud, model, cfg, default={})
    phrases = _run(errors, "phrases", key_phrases, model, cfg, default={})
    topics = _run(errors, "topics", topic_distribution, model, cfg, keywords, default={})
    read = _run(errors, "readability", readability, model, cfg, default={})
    sent = _run(errors, "sentiment", sentiment_analysis, model, cfg, default={})
    _tick("entities", "提取关键信息", 28)
    ents = _run(errors, "entities", extract_entities, model, cfg, default={})
    timeline = _run(errors, "timeline", build_timeline, model, cfg, default={})
    _tick("llm_summary", "大模型摘要", 36)
    llm = _run(errors, "llm", llm_summary, model, cfg, default={"available": False})

    # **"表格即全部内容"的文档（Excel）跳过文本形态层。**
    # 词频 / 句长 / 情感 / 主题都是在"句子"上算的，而 Excel 的"句子"是表格行
    # 拼出来的 `营业收入 | 218053.71 | 61.5%`。在这上面算句长，结论是同义反复
    # （"平均句长 22 字"说的其实是表格有几列）；算情感，等于给数字打情绪分。
    # 表格本身已经给出更好的答案，留着这些模块只会把真结论挤到后面。
    # 判据是结构（正文是否由表格生成），不是文件扩展名。
    if (model.meta or {}).get("text_from_tables"):
        keywords = phrases = topics = read = sent = timeline = {}

    # 图表规划层：先从正文反推出结构化记录集，再反推值得可视化的结论
    # ctx 把主题/关键词/实体标注传给"文本原生通道"，让无表格的文档也能重建宽表
    ctx = {"topics": (topics or {}).get("topics") or [],
           "keywords": keywords or {},
           "entities": ents or {}}
    _tick("recordsets", "还原名单与表格", 46)
    recordsets = _run(errors, "chartplan", build_recordsets, model, ents, ctx, cfg,
                      default=[])
    # 多页立项名单先合成一张逻辑表，后面的选图和名单专项看的是同一份记录。
    ro = report_options if isinstance(report_options, dict) else {}
    try:
        from .analyzers.roster_insight import merge_roster_recordsets

        recordsets = merge_roster_recordsets(
            recordsets or [], column_map=ro.get("column_map") or None)
    except Exception as exc:
        errors.append({"stage": "roster-merge", "error": f"{type(exc).__name__}: {exc}"[:160]})
    _tick("charts", "规划业务图表", 56)
    chart_plan = _run(
        errors, "chartplan", build_chart_plan, model, recordsets, keywords,
        cfg.max_chart_findings, default={"available": False, "count": 0,
                                        "findings": [], "recordsets": []},
    )
    chart_plan = _apply_narration(chart_plan, cfg, errors)

    # **叙事型文档：有事实，但不适合合并成一张图。**
    # 实测一篇科技报道 27 条事实，其中 9 条标"金额"的分别是单价 10 元、
    # 年产季产值 15.21 亿、代餐市场规模 2210 亿、每亩成本 -433 元 ——
    # 同叫"金额"，量级差 11 个数量级，排在一张图上读者只会得出错误结论。
    # 与其硬凑一张伪图，不如把这句话说出来，并把读者引到真正承载业务信息的地方：
    # 要素卡片（「这份文档说了什么」）与事实明细。
    _content_charts = [f for f in (chart_plan.get("findings") or [])
                       if f.get("src") in ("table", "triples")]
    # **表格读进来了但一张图都出不来 —— 必须说明是"没有可分组维度"，不是"没读到"。**
    # 实测一份 212 行的辅导员立项名单只有 5 列：序号 / 项目名称 / 项目批准号 /
    # 申请人 / 学校名称，每个字段都是逐行唯一，**没有一个能当分组维度**。
    # 报告里 0 张图而不解释，用户会以为系统坏了或漏读了。
    _tbl = [r for r in recordsets if getattr(r, "source", "") == "table"]
    _tbl_rows = max((len(r.rows) for r in _tbl), default=0)
    try:
        from .analyzers.roster_insight import select_roster_recordset

        _roster_ready = select_roster_recordset(recordsets) is not None
    except Exception:
        _roster_ready = False
    # 名单已经能出专项图时，不要再说「每个字段都逐行唯一、出不了分布图」。
    if _tbl_rows >= 25 and not _content_charts and not _roster_ready:
        _cols = list(getattr(_tbl[0], "columns", []) or []) if _tbl else []
        model.warnings.append(
            f"这份名单已完整解析（{_tbl_rows:,} 条记录、{len(_cols)} 个字段："
            f"{'、'.join(_cols[:8])}），但**每个字段的取值都近乎逐行唯一**，"
            f"没有一个可以当分组维度，所以出不了分布图。"
            f"要看的是上面的规模概览与下方的事实明细。".replace("**", "")
        )
    _tri_rows = next((len(r.rows) for r in recordsets
                      if getattr(r, "source", "") == "triples"), 0)
    # 只在**纯叙事文档**（没有表格）时说这句 —— 有表格的文档已经有内容层记录集，
    # 再说"事实不适合合并成图"会变成两句互相打架的说明。
    if not _content_charts and _tri_rows >= 8 and not _tbl:
        model.warnings.append(
            f"这篇文档有 {_tri_rows} 条可计量事实，但它们分属不同指标、量级相差很大，"
            f"不适合合并到一张图里比较。具体数字见「事实明细」，"
            f"要点见「这份文档说了什么」。" )
    result = {
        "schema": 1,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "doc": {
            "name": model.source_name,
            "title": __import__("docviz.extractors.base", fromlist=["clean_document_title"]).clean_document_title(
                model.title or "", model.source_name or ""
            ) or model.title or model.source_name,
            "type": model.file_type.upper(),
            "meta": model.meta,
            "warnings": model.warnings,
            "chapters": _chapter_stats(model),
        },
        "overview": overview,
        "keywords": keywords,
        "phrases": phrases,
        "topics": topics,
        "readability": read,
        "sentiment": sent,
        "entities": ents,
        "timeline": timeline,
        "llm": llm,
        "chart_plan": chart_plan,
        "excerpts": _excerpts(model, keywords),
        "errors": errors,
        "report_options": ro,
    }
    # 表格型文档（Excel）的概览卡片要换成"表格有多大"，
    # 而不是"多少字、平均句长几字"—— 后者是在表格行拼出来的文本上算的，
    # 读者要的是"几张表、多少条记录、多少字段"。
    if (model.meta or {}).get("text_from_tables"):
        rows = sum(max(0, len(t.rows) - 1) for t in (model.tables or []))
        cols = sum(len(t.rows[0]) for t in (model.tables or []) if t.rows)
        _kind = (model.meta or {}).get("table_kind") or "工作表"
        result["table_stats"] = {
            "kind": _kind,
            "unit": "个" if _kind == "文件" else "张",
            "sheets": int((model.meta or {}).get("sheets") or len(model.tables or [])),
            "tables": len(model.tables or []),
            "rows": rows,
            "fields": cols,
        }
    # 增强回执：让"这次到底有没有用上模型"变成结果里的一个字段，
    # 网页与报告页都读它，而不是各自去猜开关状态。
    result["llm_audit"] = _llm_audit(cfg, chart_plan)
    # **模型没看完整份文档，必须说出来。** 抽取有字符预算（`extract_max_chars`），
    # 而且是**从头截断**、不是抽样 —— 尾部整段模型一眼没看过。
    # 12.5 万字的财报只送前 24%，报告里若一个字不提，读者会以为整份都读过了。
    # 静默降级比报错危险得多，这条和覆盖度自检是同一个原则。
    _skipped = int((result["llm_audit"] or {}).get("extract_chars_skipped") or 0)
    if _skipped > 0:
        _tot = int(result["llm_audit"].get("extract_chars_total") or 0)
        _pct = _skipped / _tot * 100 if _tot else 0
        model.warnings.append(
            f"待大模型抽取的正文共 {_tot:,} 字"
            f"（{int(result['llm_audit'].get('extract_sent_total') or 0):,} 句），"
            f"其中末尾 {_skipped:,} 字（{_pct:.0f}%）超出单次预算 "
            f"{int(result['llm_audit'].get('extract_budget') or 0):,} 字，"
            f"没有送模型，只由规则抽取 —— 这部分的主体识别会弱一些。"
            f"可在 config.json 调大 llm.extract_max_chars（成本同比例上升）"
        )
    # 读懂了吗：读不懂必须在报告最显眼处说出来，不能靠用户自己发现图里没有内容。
    result["coverage"] = _coverage_audit(
        model, recordsets, chart_plan, ents, cfg=cfg,
        ocr_done=bool((model.meta or {}).get("ocr")))
    # 文档画像：这是什么 / 该看什么 / 关键要素。条款式文档的唯一有效输出形态。
    try:
        from .analyzers.llm_profile import profile_document

        result["profile"] = profile_document(
            model.title or model.source_name,
            [c.get("title", "") for c in (result["doc"].get("chapters") or [])],
            model.text(), cfg,
        )
        # **名单型文档的要素换成规模概览。** 模型读前 3000 字抽出来的是
        # 名单里第一条记录（`项目负责人 卢孔亿`），对 2,817 行的名单毫无意义。
        # 「共 2,817 项、覆盖 735 所高校、24 个学科」这类数字本地就能算准，
        # 而且不会错。见 analyzers/roster_profile.py。
        from .analyzers.roster_profile import apply_roster_profile

        result["profile"] = apply_roster_profile(result["profile"], recordsets)
    except Exception as exc:
        result["profile"] = None
        errors.append({"stage": "profile", "error": f"{type(exc).__name__}: {exc}"[:160]})
    # **名单型文档的专项分析**（导师要的六类图）。
    # 学校完整排名 / 地域格局 / 热点词 / 分学科关键词。
    # 这些需要知道"哪一列是学校、哪一列是学科、哪一列是题目"，是场景知识，
    # 放在 analyzers/roster_insight.py，不塞进通用的选图逻辑。
    try:
        from .analyzers.roster_insight import build_roster_insights

        _tick("roster", "计算名单结构", 70)
        result["roster"] = build_roster_insights(
            None, recordsets, cfg=cfg,
            intent=ro.get("roster_intent", None),
            column_map=ro.get("column_map") or None,
        )
        # **名单型文档不该有"文本统计"模块。**
        # 这类 PDF 的正文是表格行拼出来的（`项目名称 | 数字经济 | 张三 | 北京大学`），
        # 在上面算词频，算出来的是列名、学科名、单位名：
        # 实测「关键词权重 Top 15」第一名是 `项目`（3313 次，就是"项目名称"的"项目"），
        # 后面是 `中国` 845、`大学` 626、`管理学` 367、`经济学` 450 ——
        # 一个研究热点都没有。
        #
        # 实体同理：在 `课题名称 | 数字经济 | 张三 | 北京大学` 这种拼接文本上
        # 抽实体，抽出来的是 `文明`（来自"文明史研究"）、`史研究`、`双循环` ——
        # 全被标成"人物"。名单型文档的实体价值在表格列里（单位列、学科列），
        # 已经由「名单专项分析」覆盖了。
        #
        # 这不是"词选得不好"，是**输入本身是假的正文**。
        # Excel/CSV 早就有 `text_from_tables` 这个开关，PDF 名单没有设，
        # 所以同样的毛病一直留着。这里按结构补上（判据是"整份文档就是一张名单表"，
        # 不是文件扩展名）。
        if result["roster"]:
            for _k in ("keywords", "phrases", "topics", "readability",
                       "sentiment", "timeline", "excerpts", "entities"):
                result[_k] = {}
            # 正文字数摘要对名单没有业务含义，让模板改走名单口径的 overview。
            result["llm"] = {
                "available": False,
                "reason": "名单型文档使用名单专项结论，不展示正文字数摘要",
            }
            _cp = result.get("chart_plan") if isinstance(result.get("chart_plan"), dict) else {}
            if _cp:
                _kept = []
                _drop_parts = {
                    "序号", "编号", "情感", "实体", "论述", "进度",
                    "题目", "课题", "课题名称", "项目名称", "名称",
                }
                wanted = list(ro.get("wanted_charts") or [])
                for _f in _cp.get("findings") or []:
                    _src = _f.get("src") or ""
                    if _src and _src != "table":
                        continue
                    _dim = str(_f.get("dim") or "")
                    _parts = [p.strip() for p in re.split(r"[×xX/]", _dim) if p.strip()]
                    if any(p in _drop_parts for p in _parts):
                        continue
                    _kept.append(_f)
                _cp["findings"] = _kept
                try:
                    from .planner.roster_charts import enrich_roster_chart_plan
                    from .analyzers.roster_business import filter_charts_for_business

                    enrich_roster_chart_plan(_cp, result.get("roster") or {}, wanted)
                    filter_charts_for_business(_cp, result.get("roster") or {})
                except Exception:
                    _cp["findings"] = _kept
                    _cp["count"] = len(_kept)
                    _cp["roster_mode"] = True
                hide_topics = [str(x) for x in (ro.get("hide_topics") or []) if str(x).strip()]
                for _line in ((ro.get("scenario") or {}).get("de_emphasize") or []):
                    if "经费" in str(_line) and "经费" not in hide_topics:
                        hide_topics.append("经费")
                if hide_topics:
                    from .report.briefs import filter_findings_by_topics

                    _cp["findings"] = filter_findings_by_topics(_cp.get("findings") or [], hide_topics)
                    _cp["count"] = len(_cp["findings"])
                if wanted and "heatmap" in wanted:
                    _cp["findings"] = sorted(
                        _cp.get("findings") or [],
                        key=lambda f: 0 if (
                            (f.get("chart") or {}).get("type") == "heatmap"
                            if isinstance(f.get("chart"), dict) else False
                        ) or f.get("kind") == "cross" else 1,
                    )
                ro["show_perspectives"] = True
                missing = [m for m in (_cp.get("wanted_charts_missing") or [])]
                _note_missing_wanted_charts(ro, missing)
            # 名单报告去掉没有业务含义的章节结构；事实明细改为默认折叠（见模板）
            mods = ro.get("modules")
            if isinstance(mods, list) and mods:
                ro["modules"] = [m for m in mods if m != "structure"]
            show = ro.get("show")
            if isinstance(show, dict):
                show["structure"] = False
            ro["collapse_evidence"] = True
            # **标题被抽成表头拼接的要改回来。**
            # 名单型 PDF 没有标题页，第一行就是表头，`_guess_title` 取到的
            # 是 `课题名称姓名工作单位项目类别所在学科批准号`，直接印在报告最顶上。
            # `_guess_title` 看不到 tables（build_model 没传），所以只能在这里修。
            _head = [str(c).strip() for c in
                     ((model.tables[0].rows[0] if model.tables and model.tables[0].rows else []))]
            _hit = sum(1 for h in _head if len(h) >= 2 and h in (model.title or ""))
            if _hit >= 3:
                from pathlib import Path as _P

                model.title = _P(model.source_name).stem
                result["doc"]["title"] = model.title
            from .extractors.base import clean_document_title as _clean_title

            model.title = _clean_title(model.title or "", model.source_name or "")
            result["doc"]["title"] = model.title or result["doc"].get("title")
            # **用模型把统计结果写成分析段落。**
            # 边界在 llm_narrative 里划死了：只组织语言，不预测、不归因、不建议，
            # 且每个数字都要能在输入数据里找到（找不到整段丢弃）。
            try:
                from .report.roster_templates import emphasize_roster

                result["roster"] = emphasize_roster(result["roster"], ro.get("scenario") or {})
            except Exception:
                pass
            try:
                from .analyzers.roster_insight import attach_reader_focus

                _brief = str(ro.get("user_brief") or (ro.get("scenario") or {}).get("requirements") or "").strip()
                result["roster"] = attach_reader_focus(
                    result["roster"], recordsets, _brief,
                    column_map=ro.get("column_map") or None,
                )
            except Exception:
                pass
            try:
                from .analyzers.roster_business import apply_business_spine, filter_charts_for_business

                result["roster"] = apply_business_spine(result["roster"])
                _cp2 = result.get("chart_plan") if isinstance(result.get("chart_plan"), dict) else {}
                if _cp2:
                    filter_charts_for_business(_cp2, result.get("roster") or {})
                    wanted_now = list(ro.get("wanted_charts") or [])
                    if wanted_now:
                        have = set()
                        for _f in _cp2.get("findings") or []:
                            _chart = _f.get("chart") if isinstance(_f.get("chart"), dict) else {}
                            _t = str(_chart.get("type") or "")
                            if _t:
                                have.add(_t)
                        present = {
                            "heatmap": "heatmap" in have,
                            "donut": "donut" in have,
                            "line": "line" in have,
                            "bar-v": "bar-v" in have,
                            "bar-h": "bar-h" in have,
                            "bar": "bar-h" in have or "bar-v" in have,
                            "wordcloud": "wordcloud" in have,
                        }
                        missing_now = [w for w in wanted_now if not present.get(w)]
                        _cp2["wanted_charts_missing"] = missing_now
                        _cp2["count"] = len(_cp2.get("findings") or [])
                        _note_missing_wanted_charts(ro, missing_now)
            except Exception:
                pass
            try:
                from .analyzers.llm_narrative import write_analysis

                _tick("narrative", "大模型撰写业务叙述", 82)
                result["roster"]["narrative"] = write_analysis(result["roster"], cfg)
            except Exception:
                pass
    except Exception as exc:                 # pragma: no cover
        result["roster"] = {}
        errors.append({"stage": "roster", "error": f"{type(exc).__name__}: {exc}"[:160]})

    _tick("insights", "整理业务结论", 88)
    result["insights"] = build_insights(model, result, recordsets)

    # **名单型文档的摘要必须重写。**
    # 通用摘要说的是"全文 18.3 万字、241 句、预计阅读 353.4 分钟、
    # 核心数据：答案 2 个" —— 那是**表格行拼出来的假正文**的统计，
    # 对一份 3,578 条的立项名单没有任何意义（"答案"还是从某条课题名里误抽的）。
    # 读者要的是"这份名单有多少条、覆盖多宽、什么最热"。
    if result.get("roster"):
        from .report.roster_templates import roster_overview

        result["insights"]["overview"] = roster_overview(result["roster"])
        for _ik in ("keywords", "phrases", "topics", "readability",
                    "sentiment", "entities", "timeline"):
            result["insights"].pop(_ik, None)
    else:
        n_tables = int((model.meta or {}).get("tables") or 0) or len(model.tables or [])
        n_sent = int((result.get("overview") or {}).get("sentences") or 0)
        if n_tables >= 1 and n_sent <= 30:
            for _k in ("keywords", "phrases", "topics", "readability",
                       "sentiment", "timeline", "excerpts", "entities"):
                result[_k] = {}
            insights = result.get("insights") if isinstance(result.get("insights"), dict) else {}
            for _ik in ("keywords", "phrases", "topics", "readability",
                        "sentiment", "entities", "timeline"):
                insights.pop(_ik, None)
            result["llm"] = {
                "available": False,
                "reason": "表格未能进入名单专项分析，不展示词频与句长以免误导",
            }
            ov = str(insights.get("overview") or "")
            if "高频词" in ov or "阅读" in ov or not ov:
                insights["overview"] = (
                    f"已读到 {n_tables} 张表，但未进入名单专项分析（常见原因是记录过少）。"
                    "已隐藏词云、句长和情感等正文统计，避免把表头词当成研究结论。"
                )
            result["insights"] = insights
            warn = (
                "这份文件抽出了表格，但未进入名单专项分析。"
                "已隐藏词云、句长、情感等没有业务含义的正文统计。"
            )
            if warn not in (model.warnings or []):
                model.warnings.append(warn)
                result["doc"]["warnings"] = model.warnings
            _note_missing_wanted_charts(ro, list(ro.get("wanted_charts") or []))
    # 学术可读性自评：模型给自己生成的报告打分；失败则规则估算，不阻断。
    # 名单模式仍可附带分数；不改 roster overview / 图表计划。
    try:
        from .analyzers.llm_self_read import score_academic_readability
        result["ai_readability"] = score_academic_readability(result, cfg)
    except Exception as exc:  # pragma: no cover
        result["ai_readability"] = {
            "score": None,
            "reason": f"自评跳过：{type(exc).__name__}",
            "source": "none",
        }
        errors.append({"stage": "ai_readability", "error": f"{type(exc).__name__}: {exc}"[:160]})
    result["elapsed"] = round(time.perf_counter() - started, 2)
    return result


def _coverage_audit(model: DocumentModel, recordsets: list, chart_plan: dict,
                    entities: dict, cfg: Config | None = None,
                    ocr_done: bool = False) -> dict:
    """这份文档到底**读懂了没有**——读不懂就要自己喊出来。

    为什么必须有这一条：普适性工具最危险的行为不是报错，是**静默降级**。
    实测一份体育评论：抽出 5 条事实，却出了 10 张图（论述功能构成、情感分布、
    信息密度趋势…），看起来分析得很完整，实际没有一句在讲"这篇文档说了什么"。
    用户不会发现，因为他看到的是 10 张图。

    判据只用**可复核的计数**，不做语义判断：

      · 事实密度：每千字抽到几条可计量事实
      · 内容层图：有没有一张图讲的是"文档里的东西"（不是我们贴的标签）
      · 主体覆盖率：抽到的事实里有多少能说清"是谁"

    level 分三档：poor（没读懂，报告结论不可信）/ fair（读到一部分）/ good。
    """
    text = model.text() or ""
    n_chars = len(text)
    facts = sum(len(rs.rows) for rs in recordsets if rs.source in ("triples", "table"))
    findings = chart_plan.get("findings") or []
    content_charts = [f for f in findings if not f.get("meta")]
    table_charts = [f for f in findings if f.get("src") == "table"]
    # 主体覆盖率：只看 triples 通道（表格的行标签本来就不是"主体"）
    tri = next((rs for rs in recordsets if rs.source == "triples"), None)
    unspec = 0
    if tri is not None and tri.rows:
        unspec = sum(1 for r in tri.rows
                     if str(r.get("主体", "")).startswith("（未指明）"))
    unspec_ratio = unspec / len(tri.rows) if tri is not None and tri.rows else 0.0

    issues: list[str] = []
    # 一条事实都没抽到 —— 不管文档多短，这都是"没读懂"，必须说。
    # 实测一份 273 字的纯定性公文：0 条事实、0 张内容层图，
    # 报告里全是"论述功能构成""情感分布"这类文本层统计。
    # 用户看到 10 张图会以为分析过了 —— 这比报错更危险。
    if facts == 0 and n_chars >= 200:
        issues.append("一条可计量事实都没抽到")
    elif n_chars >= 1500 and facts < 8:
        issues.append(f"正文 {n_chars:,} 字，只抽到 {facts} 条可计量事实")
    # **表格解析成功 ≠ 没有内容层结论。**
    # 一份 212 行的辅导员立项名单只有 5 列（序号/项目名称/批准号/申请人/学校），
    # 没有学科、没有类别 —— 每个字段都是逐行唯一，**没有任何可分组维度**，
    # 所以出不了分布图。但它读得非常好：212 行、字段齐全、0 错误。
    # 原来只按"有没有内容层图"判，会把这种文档判成 poor（没读懂），
    # 而用户看到的实际是"读得很准，只是这份名单没有可分析的结构"。
    # 这是判据混淆：把"字段少"当成了"读不懂"。
    has_table_data = any(getattr(rs, "source", "") == "table" and len(rs.rows) >= 25
                         for rs in recordsets)
    if n_chars >= 800 and not content_charts and not has_table_data:
        issues.append("没有一条关于文档内容的结论，图中全是文本层统计"
                      "（论述功能 / 情感 / 信息密度这类标注）")
    if unspec_ratio >= 0.4 and tri is not None and len(tri.rows) >= 5:
        issues.append(f"{unspec_ratio:.0%} 的事实说不清「是谁」")

    if issues:
        level = "poor"
    elif has_table_data:
        # 表格已成功解析成结构化记录 —— 这就是"读懂了"。
        # 不再按"每千字 4 条"去卡：表格拼出来的正文里有大量重复的列名，
        # 用字数折算会系统性低估。
        level = "good"
    elif facts < max(3.0, n_chars / 1000 * 4) or unspec_ratio >= 0.25:
        # 阈值按**每千字 4 条**缩放，不用绝对数。
        # 绝对数会让短文档被误判：362 字的散文抽到 3 条事实（8.3 条/千字）
        # 是正常的，但"facts < 12"会把它判成 fair —— 报警一多就没人看了。
        level = "fair"
    else:
        level = "good"

    advice = ""
    if level == "poor":
        # **建议必须按实际情况生成**，不能写死三条。
        # 实测踩过：一份"已经 OCR 完成"的扫描件，报告却建议
        # 「若原文是扫描件，需先做 OCR」；而且当时大模型抽取本来就开着，
        # 又建议「打开大模型抽取」—— 三条建议里两条是错的，
        # 用户会以为程序不知道自己做了什么。
        tips: list[str] = []
        if cfg is not None and cfg.llm.extract_ready:
            tips.append("① 已启用大模型抽取，说明这份文档确实没有可计量的数据"
                        "（纯叙述、纯图片），不是抽取能力的问题")
        else:
            tips.append("① 在设置里打开「大模型抽取」，它对陌生版式明显更稳")
        if ocr_done:
            tips.append("② 这份文档已做 OCR —— OCR 只能拿到文字，拿不到表格结构，"
                        "所以图表出不来；关键数据请看上面的「这份文档说了什么」")
        else:
            tips.append("② 若原文是扫描件（图片型 PDF），需要先做 OCR")
        tips.append("③ 换 Markdown / Word 版本试试（PDF 的表格和分栏最容易丢结构）")
        advice = "。".join(tips) + "。"
    elif level == "fair":
        advice = "部分内容没读到，报告结论可参考但不宜当作完整分析。"

    return {
        "level": level,
        "chars": n_chars,
        "facts": facts,
        "content_charts": len(content_charts),
        "table_charts": len(table_charts),
        "unspecified_ratio": round(unspec_ratio, 3),
        "issues": issues,
        "advice": advice,
    }


def _llm_audit(cfg: Config, chart_plan: dict) -> dict:
    """汇总本次分析中模型实际做了什么。

    计数由 `analyzers/llm_subject` / `llm_extract` / `llm_summary` /
    `llm_narrate` / `chat_json` 在调用时写进 `cfg.llm_audit`，
    这里只做补齐与派生，不臆测：没发请求就是 0 次。
    """
    audit = dict(getattr(cfg, "llm_audit", {}) or {})
    info = chart_plan.get("narration_info") or {}
    for k in ("requests", "failed", "cache_hits", "resolved", "candidates", "capped",
              "extract_budget", "extract_chars_total", "extract_chars_used",
              "extract_chars_skipped", "extract_sent_total", "extract_sent_used",
              "extract_requests", "extract_failed", "extract_cache_hits",
              "extract_kept", "extract_dropped", "llm_calls", "summary_ok"):
        audit.setdefault(k, 0)
    # 抽取通道的缓存命中以前只写在 extract_cache_hits，网页回执却只看
    # cache_hits —— 复用缓存时会误报"开关开着但没有返回结果"。
    audit["cache_hits"] = int(audit.get("cache_hits") or 0) + int(
        audit.get("extract_cache_hits") or 0)
    # 体裁路由：rules_first = 只补规则抽空的句子；llm_full = 规则覆盖度过低，
    # 整份交给模型。报告页据此说明"这次为什么用了模型"。
    audit.setdefault("route", "rules_first")
    # **成本**：token × 单价。没有 usage 的调用（模型没返回）不计入，
    # 所以这个数字是**下限**，不是账单。宁可少报也不虚报。
    tin = int(audit.get("tokens_in") or 0)
    tout = int(audit.get("tokens_out") or 0)
    audit["tokens_in"] = tin
    audit["tokens_out"] = tout
    audit["tokens_total"] = tin + tout
    audit["cost_cny"] = round(
        tin / 1e6 * float(cfg.llm.price_in or 0)
        + tout / 1e6 * float(cfg.llm.price_out or 0), 4)
    audit["model"] = cfg.llm.model or ""
    audit["narration"] = chart_plan.get("narration") or ""
    audit["narration_applied"] = int(info.get("applied") or 0)
    # 优先保留模块自己写的错误；否则用 narration_info.reason
    if not audit.get("narration_reason"):
        audit["narration_reason"] = str(
            audit.get("narration_error")
            or info.get("reason")
            or "")
    # 汇总可读错误，供网页红条直接展示，避免只剩一句"检查 config"。
    # narration_reason 里常有"没有可改写的结论"这类正常说明，不当作失败。
    err = (audit.get("last_error") or audit.get("extract_error")
           or audit.get("summary_error") or audit.get("narration_error") or "")
    if not err:
        nr = str(audit.get("narration_reason") or "")
        if nr and ("失败" in nr or "HTTP" in nr or "未配置" in nr or "无法解析" in nr):
            err = nr
    audit["error"] = str(err)[:240]
    # **mode 要如实反映"这次到底用了模型做什么"**。
    # 原来只看 `enabled` 和 `subject_resolve`，于是抽取通道明明跑了
    # （`extract_candidates` 有数），mode 却显示 `off` —— 用户会以为没用模型。
    if cfg.llm.extract_ready:
        audit["mode"] = "extract"
    elif cfg.llm.enabled:
        audit["mode"] = "full"
    elif cfg.llm.subject_resolve:
        audit["mode"] = "subject"
    else:
        audit["mode"] = "off"
    audit["used"] = bool(
        audit["requests"] or audit["cache_hits"] or audit["narration_applied"]
        or audit["extract_requests"] or audit["llm_calls"]
        or audit.get("summary_ok"))
    return audit


def _apply_narration(chart_plan: dict, cfg: Config, errors: list[dict]) -> dict:
    """按档位决定每张图下面有没有"文字解读"。

    off  = 只留图 + 口径（口径属于"怎么读这张图"，不是解读，不关）
    rule = 规则生成的结论句（默认）
    llm  = 模型润色，但出现图里没有的数字就整条弃用，回退 rule
    """
    mode = str(getattr(cfg, "narration", "rule") or "rule").lower()
    if mode not in ("off", "rule", "llm"):
        mode = "rule"
    findings = chart_plan.get("findings") or []
    chart_plan["narration"] = mode
    chart_plan["narration_note"] = {
        "off": "每张图只保留图与口径说明，不生成文字结论",
        "rule": "每张图的文字结论由规则的统计口径直接生成，不含模型推断",
        "llm": "文字结论由模型润色，只允许复述图内已有的数字",
    }[mode]

    if mode == "off":
        for f in findings:
            f["claim"] = ""
        return chart_plan
    if mode == "llm":
        info = _run(errors, "narration", narrate_findings, findings, cfg,
                    default={"applied": 0, "reason": "解读模块未执行"})
        chart_plan["narration_info"] = info
        # 模型没接上或整批被判为幻觉时，留着规则原句，报告照样能读
    for f in findings:
        f.setdefault("narration", "rule")
    return chart_plan


def analyze_file(path: str | Path, cfg: Config | None = None) -> tuple[DocumentModel, dict]:
    cfg = cfg or Config.load()
    model = extract_file(path, cfg)
    return model, analyze(model, cfg)
