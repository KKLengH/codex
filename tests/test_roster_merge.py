"""多页名单合并、题名禁词、分析轴过滤。不联网。"""

from __future__ import annotations

from docviz.analyzers.roster_insight import build_roster_insights
from docviz.config import Config, apply_llm_request, public_llm_presets
from docviz.models import DocumentModel, Paragraph, TableBlock
from docviz.pipeline import analyze
from docviz.planner.records import RecordSet, _profile
from docviz.report.briefs import apply_brief
from docviz.report.options import default_options, parse_report_options


def _rs(name: str, columns: list[str], rows: list[dict]) -> RecordSet:
    rs = RecordSet(name=name, source="table", columns=columns, rows=rows)
    _profile(rs)
    return rs


def _pages() -> list[RecordSet]:
    """三张表头不完全相同的名单页，合计 30 行。"""
    titles_a = [f"数字经济与乡村振兴研究{i}" for i in range(10)]
    titles_b = [f"人工智能治理机制研究{i}" for i in range(10)]
    titles_c = [f"数字经济协同创新路径{i}" for i in range(10)]
    units = (["山东大学"] * 4 + ["北京大学"] * 3 + ["复旦大学"] * 2 + ["山东师范大学"])
    page_a = _rs(
        "表格 1：序号 / 项目类别 / 学科分类 / 项目名称",
        ["序号", "项目类别", "学科分类", "项目名称", "负责人", "依托单位"],
        [{
            "序号": str(i + 1),
            "项目类别": "重大招标项目",
            "学科分类": "应用经济",
            "项目名称": "项目名称" + titles_a[i] + "大学学院一般项目",
            "负责人": f"甲{i}",
            "依托单位": units[i],
        } for i in range(10)],
    )
    page_b = _rs(
        "表格 2：序号 / 项目类别 / 学科 / 项目名称",
        ["序号", "项目类别", "学科", "项目名称", "负责人", "工作单位"],
        [{
            "序号": str(i + 1),
            "项目类别": "重点项目",
            "学科": "管理学",
            "项目名称": titles_b[i] + "项目大学学院",
            "负责人": f"乙{i}",
            "工作单位": units[i],
        } for i in range(10)],
    )
    page_c = _rs(
        "表格 3：序号 / 项目类别 / 项目名称 / 负责人",
        ["序号", "项目类别", "项目名称", "负责人", "主管单位", "学科分类"],
        [{
            "序号": str(i + 1),
            "项目类别": "一般项目",
            "项目名称": titles_c[i],
            "负责人": f"丙{i}",
            "主管单位": units[i],
            "学科分类": "社会学",
        } for i in range(10)],
    )
    return [page_a, page_b, page_c]


def test_merge_activates_roster():
    roster = build_roster_insights(None, _pages(), cfg=Config())
    assert roster.get("active")
    assert roster.get("school", {}).get("total") == 30
    names = [x["name"] for x in roster["school"]["top"]]
    assert names[0] == "山东大学"
    assert roster["school"]["top"][0]["count"] == 12
    assert "hot" in roster and "region" in roster and "disc_keywords" in roster


def test_denylist_drops_project_token():
    roster = build_roster_insights(None, _pages(), cfg=Config())
    words = [x["word"] for x in (roster.get("hot") or {}).get("top") or []]
    assert words, "题名热点不应为空"
    assert "项目" not in words
    assert all("项目" not in w for w in words)
    assert all(w not in ("大学", "学院", "一般项目", "山东省") for w in words)
    blob = "".join(words)
    assert "数字" in blob or "经济" in blob or "乡村" in blob or "振兴" in blob or "人工智能" in blob


def test_intent_filters_keys():
    roster = build_roster_insights(None, _pages(), cfg=Config(), intent=["school"])
    assert "school" in roster
    for key in ("hot", "region", "by_type", "disc_keywords", "pairs", "policy_gap", "research_regions"):
        assert key not in roster, key


def test_column_map_override():
    rows = []
    for i in range(12):
        rows.append({
            "序号": str(i + 1),
            "项目名称": f"数字经济专题{i}",
            "甲栏": "山东大学" if i < 8 else "北京大学",
            "负责人": f"人{i}",
        })
    rs = _rs("名单", ["序号", "项目名称", "甲栏", "负责人"], rows)
    # 再来一页，列名换成同义词，确认仍能并
    rows2 = [{
        "序号": str(i + 1),
        "课题名称": f"乡村振兴专题{i}",
        "工作单位": "复旦大学" if i < 8 else "山东大学",
        "申请人": f"乙{i}",
    } for i in range(16)]
    rs2 = _rs("续表", ["序号", "课题名称", "工作单位", "申请人"], rows2)
    roster = build_roster_insights(
        None, [rs, rs2], cfg=Config(),
        column_map={"unit": "甲栏", "title": "项目名称"},
    )
    # 甲栏只存在于第一页；第二页的单位仍应经由「工作单位」角色并进来。
    assert roster.get("school", {}).get("total") == 28
    assert any(x["name"] == "复旦大学" for x in roster["school"]["top"])


def test_section_heading_becomes_type():
    a = _rs(
        "一、重大招标项目（8 项）",
        ["序号", "项目名称", "依托单位"],
        [{"序号": str(i + 1), "项目名称": f"重大题名{i}数字经济", "依托单位": "山东大学"} for i in range(12)],
    )
    b = _rs(
        "四、青年项目（200 项）",
        ["序号", "课题名称", "工作单位"],
        [{"序号": str(i + 1), "课题名称": f"青年题名{i}数字经济", "工作单位": "北京大学"} for i in range(14)],
    )
    roster = build_roster_insights(None, [a, b], cfg=Config(), intent=["school", "by_type"])
    labels = roster.get("school", {}).get("type_labels") or []
    assert "重大招标项目" in labels
    assert "青年项目" in labels


def test_brief_and_options():
    opts = apply_brief(default_options(), "按单位排名，看学科热点，不要共现")
    assert "school" in opts["roster_intent"]
    assert "disc_keywords" in opts["roster_intent"]
    assert "pairs" not in opts["roster_intent"]
    assert "region" in opts["roster_intent"]
    assert opts["brief_unapplied"] == []
    only = apply_brief(default_options(), "只要单位排名")
    assert only["roster_intent"] == ["school"]
    parsed = parse_report_options({
        "roster_intent": ["school", "nope", "hot"],
        "column_map": {"unit": "工作单位", "extra": "忽略", "title": ""},
    })
    assert parsed["roster_intent"] == ["school", "hot"]
    assert parsed["column_map"] == {"unit": "工作单位"}


def test_llm_preset_no_key_leak():
    cfg = Config()
    cfg.llm.api_key = "secret-key"
    cfg.llm.model = "old-model"
    cfg.llm.base_url = "https://old.example/v1"
    cfg.llm.presets = [
        {"id": "flash", "label": "快速", "base_url": "https://api.example/v1",
         "model": "demo-flash", "api_key": "should-not-copy"},
    ]
    public = public_llm_presets(cfg)
    assert public == [{"id": "flash", "label": "快速", "model": "demo-flash"}]
    assert "secret" not in str(public)
    err = apply_llm_request(cfg, "missing")
    assert err and "未知" in err
    assert apply_llm_request(cfg, "flash", "temp-model") is None
    assert cfg.llm.model == "temp-model"
    assert cfg.llm.base_url == "https://api.example/v1"
    assert cfg.llm.api_key == "secret-key"


def test_analyze_multipage_document_offline():
    """合成 DocumentModel：多张同构表走完整管线，报告口径里不出现阅读分钟。"""
    def grid(header, body):
        return [header, *body]

    def body(kind, n, unit):
        rows = []
        for i in range(n):
            rows.append([
                str(i + 1), kind, "应用经济",
                f"数字经济与乡村振兴{kind}{i}",
                f"人{i}", unit,
            ])
        return rows

    h1 = ["序号", "项目类别", "学科分类", "项目名称", "负责人", "依托单位"]
    h2 = ["序号", "项目类别", "学科", "项目名称", "负责人", "工作单位"]
    model = DocumentModel(
        source_name="2024-山东省拟立项名单.pdf",
        file_type="pdf",
        title="2024年度省社科规划研究项目拟立项名单",
        paragraphs=[Paragraph(text="2024年度省社科规划研究项目拟立项名单", kind="body")],
        tables=[
            TableBlock(rows=grid(h1, body("重大招标项目", 16, "山东大学")), page=1,
                       caption="一、重大招标项目"),
            TableBlock(rows=grid(h2, body("青年项目", 16, "北京大学")), page=3,
                       caption="四、青年项目"),
        ],
        meta={"pages": 4, "tables": 2},
    )
    cfg = Config()
    cfg.llm.enabled = False
    cfg.llm.extract_resolve = False
    cfg.llm.subject_resolve = False
    cfg.llm.table_resolve = False
    cfg.llm.profile_resolve = False
    cfg.llm.api_key = ""
    cfg.llm.base_url = ""
    cfg.llm.model = ""
    result = analyze(model, cfg, report_options={"roster_intent": ["school", "hot", "region"]})
    roster = result["roster"]
    assert roster.get("school", {}).get("total") == 32
    assert "by_type" not in roster
    overview = result["insights"]["overview"]
    assert "阅读" not in overview
    assert "分钟" not in overview
    assert "万字" not in overview
    assert "预计" not in overview
    assert result["keywords"] == {}
    assert result["sentiment"] == {}
    words = [x["word"] for x in (roster.get("hot") or {}).get("top") or []]
    assert "项目" not in words


if __name__ == "__main__":
    test_merge_activates_roster()
    test_denylist_drops_project_token()
    test_intent_filters_keys()
    test_column_map_override()
    test_section_heading_becomes_type()
    test_brief_and_options()
    test_llm_preset_no_key_leak()
    test_analyze_multipage_document_offline()
    print("ok")
