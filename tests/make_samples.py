"""生成三种格式的测试样本，用于冒烟测试。"""

from __future__ import annotations

from pathlib import Path

OUT = Path(__file__).parent

DOC = """# 2026 年高校科研立项数据分析报告

## 一、总体情况

2026 年全国高校科研立项工作已于 3 月 15 日全面启动。根据教育部科学技术司公布的数据，本年度共收到申报项目 12480 项，较 2025 年增长 12.4%，立项数量达到近五年的最高水平。

从总体规模看，立项经费总额达到 86.5 亿元，同比增长 9.8%。其中，国家自然科学基金委员会资助的项目占比最高，达到 34.2%。教育部人文社会科学研究项目紧随其后，占比 21.7%。

项目负责人李文博教授指出，本年度申报质量显著提升，选题聚焦国家重大战略需求的比例从去年的 46% 上升到 58%。这一变化反映出高校科研正在加速向应用导向转型。

## 二、学科门类分布

从学科分布来看，工学类项目数量最多，共计 4210 项，占总量的 33.7%。理学类项目 2870 项，占比 23.0%。医学类项目 1960 项，占比 15.7%。管理学、经济学与教育学分列其后。

值得注意的是，交叉学科项目数量增长最为迅猛，从 2024 年的 620 项增长到 2026 年的 1580 项，增幅达到 154.8%。清华大学、北京大学、浙江大学在交叉学科立项中排名前三。

不过，部分高校反映，交叉学科的评价机制仍然不够完善，评审标准存在争议。这在一定程度上制约了青年学者申报的积极性。

## 三、省域分布特征

从省域分布看，北京市以 1860 项位居首位，江苏省 1520 项位列第二，上海市 1340 项排名第三。三省合计占全国总量的 37.8%。

中部地区表现亮眼，湖北省立项数量同比增长 18.6%，安徽省增长 16.3%，增速明显高于全国平均水平。西部地区虽然总量仍然偏低，但四川省、陕西省的增长速度已经超过东部部分省份。

区域不平衡的问题依然存在。青海、宁夏、西藏三省区立项数合计不足 200 项，与东部发达省份差距较大。专家建议，应进一步优化区域资源配置，加大对西部高校的支持力度。

## 四、高校表现与院校层级

从高校表现看，"双一流"建设高校共立项 7240 项，占总量的 58.0%。地方高校立项 5240 项，占比 42.0%。地方高校的立项数量首次出现明显提升。

在非"双一流"高校中，深圳大学、南方科技大学、上海科技大学表现突出，立项数量均进入全国前三十。这些学校凭借灵活的机制和充足的经费投入，实现了科研产出的快速提升。

## 五、选题热点分析

通过对项目名称与关键词的统计，本年度选题热点集中在以下领域：人工智能与大模型应用、碳中和与能源转型、生物医药与精准医疗、集成电路与芯片设计、乡村振兴与农业农村现代化。

人工智能相关项目数量达到 1420 项，是最热门的选题方向。其中，大模型在教育、医疗、制造等垂直领域的应用研究占比超过六成。

碳中和方向立项 960 项，重点聚焦新型储能技术、碳捕集与封存、绿色低碳工艺改造。国家自然科学基金委员会与科技部联合资助的重大项目有 12 项落地在这一领域。

## 六、问题与建议

尽管本年度立项工作取得了显著成效，但仍然存在一些值得关注的问题。首先，部分项目存在选题重复、研究内容空心化的现象。其次，青年学者获得资助的难度依然较大，35 岁以下项目负责人占比仅为 18.4%。第三，项目结题验收的刚性约束不足，部分项目延期严重。

为此，我们建议：一是完善分类评价体系，对基础研究与应用研究采取差异化的评价标准；二是设立青年学者专项通道，将 35 岁以下负责人占比提升到 30% 以上；三是强化过程管理与结题考核，建立项目全周期评价机制。

总体来看，2026 年高校科研立项呈现出规模扩大、结构优化、质量提升的良好态势。未来应继续推动科研资源向关键领域和优秀人才集中，为高水平科技自立自强提供坚实支撑。
"""


def make_md() -> Path:
    p = OUT / "sample.md"
    p.write_text(DOC, encoding="utf-8")
    return p


def make_docx() -> Path:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.core_properties.title = "2026 年高校科研立项数据分析报告"
    doc.core_properties.author = "高等教育研究所"
    for line in DOC.split("\n"):
        s = line.strip()
        if not s:
            continue
        if s.startswith("# "):
            doc.add_heading(s[2:], level=1)
        elif s.startswith("## "):
            doc.add_heading(s[3:], level=2)
        else:
            para = doc.add_paragraph(s)
            para.style.font.size = Pt(11) if para.style and para.style.font else None
    p = OUT / "sample.docx"
    doc.save(p)
    return p


def make_pdf() -> Path:
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    y = 60
    font = "china-s"
    for line in DOC.split("\n"):
        s = line.strip()
        if not s:
            y += 8
            continue
        if s.startswith("# "):
            size, y = 20, y + 16
        elif s.startswith("## "):
            size, y = 15, y + 12
        else:
            size = 10.5
        text = s.lstrip("#").strip()
        # 简易排版：按每行约 44 个汉字宽度换行
        width = 44 if size == 10.5 else int(44 * 10.5 / size)
        chunks = [text[i:i + width] for i in range(0, len(text), width)] or [text]
        for c in chunks:
            if y > 780:
                page = doc.new_page()
                y = 60
            page.insert_text((56, y), c, fontsize=size, fontname=font)
            y += size * 1.75
        y += 4
    p = OUT / "sample.pdf"
    doc.save(p)
    doc.close()
    return p


if __name__ == "__main__":
    for f in (make_md(), make_docx(), make_pdf()):
        print(f"{f.name}  {f.stat().st_size / 1024:.1f} KB")
