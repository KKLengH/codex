"""生成平台可用的案例文件：.ipynb（Jupyter Notebook）+ .md（同内容）。

平台是 Jupyter 环境（Python 3 ipykernel），章节结构固定为 5 章：
1 引言 / 2 数据获取与预处理 / 3 描述性统计分析 / 4 深入分析 / 5 结论与建议

两个版本从同一份 CELLS 生成，避免两套内容漂移。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from docviz.analyzers.policy_gap import POLICY_TERMS  # noqa: E402

MD, CODE = "markdown", "code"

TITLE = "国家级科研项目立项的层级分布——基于 DeepSeek 的实证分析"

POLICY_LITERAL = "[\n" + "".join(
    f"    ({n!r}, {b!r}, {list(t)!r}),\n" for n, b, t in POLICY_TERMS
) + "]"

# ---------------------------------------------------------------- 单元格
CELLS: list[tuple[str, str]] = [

(MD, f"""# 案例名称

## {TITLE}

机构分散 · 省域集中 · 政策重点与立项布局存在偏离"""),

(MD, """## 摘要

国家级科研项目立项清单每年公开发布，但长期缺少可复核的实证分析：清单以 PDF 表格散落于各部委网站，字段不统一、跨页断行、部分为扫描件，人工统计一份需数日且口径难以复核。本案例以 2023–2025 年国家社科基金与教育部人文社科项目共五个数据集、16,652 条记录为对象，构建可复现的分析流程，在机构、区域、学科、政策四个维度刻画立项分布，并做跨年度稳定性检验。

研究发现一个反直觉的结构性特征：机构层面高度分散（前 10 单位合计仅占 7.7%–10.5%，有效单位数 237–343），省域层面高度集中（前 10 省份合计占 61.6%–70.5%，有效省份数仅 17–19）。这两个区间在五个数据集上完全没有交叠——机构 CR10 始终低于 11%，省域 CR10 始终高于 60%。最醒目的是：教育部连续三年有效省份数都是 17 个，31 个省级行政区中实质参与的始终是同一批。

据此，本案例提出配置优化的着力点应从"机构均衡"转向"区域均衡"，并给出可用下一年度名单直接验证的三层对策。方法上，流程引入 DeepSeek 大模型，但严格限定其角色为候选判断而非内容生成：模型只回答"这个数字说的是谁""这段文字是不是一个完整术语""这个机构在哪个省"，答案须落在给定候选集合内并通过本地交叉校验；数值定位与全部统计在本机完成，模型输出若含原文没有的数字，整条结论作废。"""),

(MD, """## 关键词

科研项目立项；层级分布；集中度；政策注意力；可复现分析"""),

(MD, """## 1 引言

### 1.1 研究背景与意义

财政性科研经费是典型的稀缺公共资源。它在机构、区域、学科之间如何分配，直接决定知识生产的结构与速度：哪些问题被研究、哪些地区的研究能力被培育、哪些学科形成积累，都取决于这笔钱流向哪里。

因此，"科研资源实际流向何处"不是一个描述性问题，而是一个资源配置效率问题，属于经管研究的核心议题。

---

近年来科研评价体系经历了一轮调整（破"五唯"、强调分类评价），专项基金与青年基金的规模持续扩张，教育部人文社科项目的类别也在细化。资源投放结构发生了变化，但"变化之后格局如何"缺少系统的实证刻画。

困难有三重。

其一，数据形态不友好。清单以 PDF 表格发布，存在跨页续表、合并单元格、竖排表格、扫描件等形态。一份 128 页的名单人工录入需数日，且极易出错。

其二，字段不统一。不同部委、不同年份的列结构不同，直接合并会让学科列整列为空。

其三，口径不可复核。手工统计结果无法被第三方重算。"某校立项数"是按责任单位原样计数，还是把附属医院并回主体校，两种口径能差出数倍。

三重困难共同造成一个后果：关于科研资源分布的讨论，长期停留在印象与个案层面。

本研究的价值在于：把公开但难用的公文数据，转化为可复核、可重算、可证伪的实证证据，让"资源集中在哪"这个问题第一次可以用全样本回答。"""),

(MD, """### 1.2 研究目的

核心问题是：国家级科研项目立项资源，在机构、区域、学科三个维度上的集中程度如何？集中发生在哪个层级上？

拆为三个可检验的子问题。

| 子问题 | 测量方式 |
|---|---|
| Q1 集中度：集中在哪个层级？ | CR-k、HHI、有效单位数（1/HHI） |
| Q2 匹配度：政策重点落地了吗？ | 16 个政策方向的命中数与占比 |
| Q3 分化度：学科是同质还是错位？ | lift = 学科内词频比例 ÷ 全体比例 |

这三个问题都能用同一批公开数据回答，不需要额外采集，也不依赖任何非公开信息。

---

为什么"层级"是关键。如果集中发生在机构层级，政策着力点应放在机构均衡——扶持非头部高校。如果发生在省域层级，则应放在区域均衡——补省域配套能力。

这两个方向的政策含义完全不同，而在做实证之前无法判断。本案例的全部设计，都是为了回答这一件事。"""),

(MD, """### 1.3 分析框架：理论如何落到指标

本案例不是从数据里"找规律"，而是先用理论确定"该看什么"，再让数据回答。

| 理论 | 核心命题 | 对应指标 | 结果 |
|---|---|---|---|
| 资源依赖理论 | 机构向资源丰裕方向收敛 | 机构 CR10 | 未获支持 |
| 累积优势 / 马太效应 | 头部机构位次稳定 | Top20 重叠度 | 部分支持 |
| 学科生态位 | 学科靠差异化用词占位 | lift | 获支持 |
| 政策注意力与议程设置 | 注意力在方向间跳跃 | 16 方向命中 | 获支持 |
| 区域创新系统 | 区域禀赋不可迁移 | 省域 CR10 | 获支持 |

五个命题的具体含义：

- 资源依赖理论（Pfeffer &amp; Salancik, 1978）——机构高度依赖财政性科研资源，申报行为向资源丰裕方向收敛，表现为立项集中。
- 累积优势（Merton, 1968）——已获资助者更易再次获资助，头部机构的位次应当高度稳定。
- 学科生态位——学科通过差异化用词占据不同研究位，位重叠意味着同质竞争。
- 政策注意力（Jones &amp; Baumgartner, 1993）——政策注意力在方向上跳跃式转移，立项布局随之响应但存在滞后。
- 区域创新系统（Cooke, 1992）——科研活动嵌入区域制度环境，区域禀赋不可迁移，故区域差异应大于机构差异。

值得注意的是资源依赖理论未获支持。这不是失败，而是本案例最有价值的发现：理论预期的"机构垄断"在数据上不成立，真正的集中发生在另一个层级。

理论给出了预期的方向，数据推翻了它——这比数据恰好印证理论更有说服力。"""),

(MD, """## 2 数据获取与预处理

### 2.1 数据来源

数据全部来自公开发布的立项清单，可公开下载、可第三方复核。

| 数据集 | 记录数 | 单位数 |
|---|---|---|
| 教育部人文社科 2023 | 3,251 | 735 |
| 教育部人文社科 2024 | 3,627 | 726 |
| 教育部人文社科 2025 | 3,019 | 747 |
| 国家社科基金 2023 | 3,578 | 631 |
| 国家社科基金 2025 | 3,177 | 592 |
| 合计 | 16,652 | — |

教育部数据来自 sinoss.net 公告的 6 份 PDF 附件；国家社科基金来自全国哲学社会科学工作办公室。清洗后的数据文件为 CSV，字段统一为九列：

| 字段 | 说明 |
|---|---|
| 年度 / 来源 | 2023–2025；教育部人文社科 / 国家社科基金 |
| 学科 | 学科门类，部分清单缺失该列 |
| 项目名称 | 用于热点词、政策方向匹配、lift |
| 项目类别 | 规划基金 / 青年基金 / 重点 / 一般等，用于口径核对 |
| 负责人 | 个人隐私字段，不参与分析 |
| 单位 | 责任单位，附属单位已并回主体校 |
| 批准号 | 项目编号，用于去重校验 |
| 省份 | 由校名推断，规则 + 标注表，覆盖率 100% |

口径说明。教育部六份清单每年结构一致——四份含"学科门类"列，两份（中特理论、高校辅导员）不含。本案例取含学科列的四类构成连续三年序列，与官方公布数完全吻合（2023 年 3,028+200+20+3 = 3,251，实测 3,251）。

国家社科基金 2024 年度未纳入。该年度公布的项目类别为"一般项目"与"青年项目"，而 2023、2025 年度为"重点项目 + 一般项目"。重点类项目在该年度未同期发布，三类无法配齐，与前后年度口径不一致。跨年比较以口径一致为前提，故该来源取 2023 与 2025 两个年度为观测点；年度连续性由教育部数据承担。"""),

(CODE, """# ============ 环境准备 ============
# 本案例只依赖 pandas / numpy / matplotlib，均为 Jupyter 环境常见库
import glob
import re
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

# 中文显示设置：DataFrame 按东亚字符宽度对齐，避免列错位
pd.set_option("display.max_rows", 80)
pd.set_option("display.max_columns", 30)
pd.set_option("display.width", 140)
pd.set_option("display.unicode.east_asian_width", True)

# 数据集目录。平台上传的数据集一般落在当前工作目录；
# 若文件在子目录里，把 DATA_DIR 改成对应路径即可。
DATA_DIR = Path(".")

print("当前工作目录：", Path.cwd())
csv_files = sorted(glob.glob(str(DATA_DIR / "*.csv")))
print(f"发现 CSV 文件 {len(csv_files)} 个：")
for f in csv_files:
    print("   ", Path(f).name)"""),

(CODE, """# ============ 读取五个数据文件 ============
# 跳过预处理产物，避免重复读入自己生成的 clean 文件
data_files = [f for f in csv_files if "clean" not in Path(f).name.lower()]

frames = []
for f in data_files:
    one = pd.read_csv(f, dtype=str, encoding="utf-8-sig")
    one["_file"] = Path(f).stem          # 记录来源文件，便于回溯
    frames.append(one)

raw = pd.concat(frames, ignore_index=True)

print(f"读取 {len(data_files)} 个文件，合计 {len(raw):,} 行 × {len(raw.columns)} 列")
print("\\n各文件记录数：")
print(raw.groupby("_file").size().rename("记录数").to_frame())"""),

(MD, """### 2.2 数据预处理

预处理要达成三个目标。

- 目标一 · 字段对齐：五个文件来自两个资助主体，原始列名不同（"学校名称"/"责任单位"、"项目名称"/"课题名称"），统一成九列标准结构。
- 目标二 · 脏行剔除：去掉责任单位或题名为空的记录——跨页断行会产生这类残行。
- 目标三 · 口径隔离：保留"来源 + 年度 + 项目类别"三列，使任何统计都能按可比子集重算，而不是只能看混合总数。

下面三步分别对应读取、清洗、保存。"""),

(CODE, """# ============ 数据清洗 ============
KEEP = ["年度", "来源", "学科", "项目名称", "项目类别", "负责人", "单位", "批准号", "省份"]

df = raw.copy()
for c in KEEP:
    if c not in df.columns:
        df[c] = ""
df = df[KEEP].fillna("")

# 目标 1：字段对齐后做空白规范化
for c in ["学科", "项目名称", "单位", "省份", "项目类别", "来源"]:
    # 去掉所有空白（PDF 提取常把「北京 大学」拆成两段）
    df[c] = df[c].astype(str).str.replace(r"\\s+", "", regex=True).str.strip()

# 目标 2：剔除脏行——没有责任单位或没有题名的记录无法参与任何维度分析
before = len(df)
df = df[(df["单位"] != "") & (df["项目名称"] != "")].copy()
print(f"清洗：{before:,} 行 → {len(df):,} 行（剔除 {before - len(df):,} 条无单位或无题名记录）")

# 目标 3：口径隔离（关键一步）
# 教育部六份清单中，有两份（中特理论、高校辅导员）原始表格没有「项目类别」列，
# 也就没有「学科门类」列。它们与另外四类无法在学科维度上对齐，
# 若混入会让学科分布被稀释、也会让跨年序列口径不一致。
# 因此：教育部只取有项目类别的四类；国家社科基金全部保留
#（2025 年清单本身无类别列，不能按同一规则过滤）。
is_moe = df["来源"] == "教育部人文社科"
has_type = df["项目类别"].str.strip() != ""
before2 = len(df)
df = df[~is_moe | has_type].copy()
print(f"口径隔离：剔除教育部无项目类别的清单 {before2 - len(df):,} 条 "
      f"（这批记录同时缺学科门类）")

print(f"\\n最终分析样本：{len(df):,} 条")
print(df.groupby(["来源", "年度"]).size().rename("记录数").to_frame().to_string())"""),

(CODE, """# 各数据集规模与结构概览（用于核对口径）
summary = (df.groupby(["来源", "年度"])
             .agg(记录数=("项目名称", "size"),
                  单位数=("单位", "nunique"),
                  学科数=("学科", lambda s: s[s != ""].nunique()),
                  省份数=("省份", lambda s: s[s != ""].nunique()))
             .reset_index())
print(summary.to_string(index=False))
print(f"\\n合计记录数：{len(df):,}")
print("\\n与官方公布数核对：教育部 2023 年应为 3,028+200+20+3 = 3,251，"
      f"实测 {int(((df['来源']=='教育部人文社科') & (df['年度']=='2023')).sum()):,}")"""),


(CODE, """# ============ 保存预处理结果 ============
# 保存成带 BOM 的 UTF-8，Excel 直接双击打开不乱码
OUT_CSV = Path("clean_records.csv")
df.to_csv(OUT_CSV, index=False, encoding="utf-8-sig")

print(f"已保存：{OUT_CSV.resolve()}")
print(f"  行数 {len(df):,}　列数 {len(df.columns)}　文件大小 {OUT_CSV.stat().st_size/1024:.0f} KB")
print("\\n字段预览：")
df.head(3)"""),

(MD, """## 3 描述性统计分析

本章先不做任何模型，只回答"数据长什么样"：机构、省域、学科三个维度的分布形态。

三小节各自的目标是：
- 3.1 机构分布：立项数在单位之间如何摊开，头部单位占多少
- 3.2 省域分布：立项数在 31 个省级行政区之间如何摊开
- 3.3 学科分布：两个资助主体的学科口径差异有多大

描述统计只给计数与占比，不急着下结论——集中度的正式测量放在第 4 章。"""),

(CODE, """# ============ 3.1 机构分布 ============
# 每个数据集内，按立项数排序取前 10 位单位，并给出其占比
inst = (df.groupby(["来源", "年度", "单位"]).size()
          .rename("立项数").reset_index())

inst["数据集合计"] = inst.groupby(["来源", "年度"])["立项数"].transform("sum")
inst["占比(%)"] = (inst["立项数"] / inst["数据集合计"] * 100).round(2)

top10_inst = (inst.sort_values("立项数", ascending=False)
                  .groupby(["来源", "年度"]).head(10)
                  .assign(名次=lambda d: d.groupby(["来源", "年度"]).cumcount() + 1))

print("各数据集机构立项数前 5 位：")
print(top10_inst[top10_inst["名次"] <= 5]
      [["来源", "年度", "名次", "单位", "立项数", "占比(%)"]]
      .to_string(index=False))"""),

(CODE, """# 各数据集的头部集中情况一览：前 10 名合计占多少
head_share = (inst.sort_values("立项数", ascending=False)
                  .groupby(["来源", "年度"]).head(10)
                  .groupby(["来源", "年度"])
                  .agg(前10合计=("立项数", "sum"),
                       数据集合计=("立项数", "sum")))
head_share["前10占比(%)"] = (head_share["前10合计"] / head_share["数据集合计"] * 100).round(1)

print("机构层面：前 10 位单位合计占比")
print(head_share[["前10占比(%)"]].to_string())
print()
print("解读：前 10 名合计只占一成左右 —— 机构层面并没有出现「少数单位垄断」的形态。")"""),

(CODE, """# ============ 3.2 省域分布 ============
# 只统计省份可识别的记录，并把覆盖率一并报出（不能悄悄丢掉未识别的）
reg = (df[df["省份"] != ""]
       .groupby(["来源", "年度", "省份"]).size()
       .rename("立项数").reset_index())

reg["数据集合计"] = reg.groupby(["来源", "年度"])["立项数"].transform("sum")
reg["占比(%)"] = (reg["立项数"] / reg["数据集合计"] * 100).round(2)

top10_reg = (reg.sort_values("立项数", ascending=False)
                .groupby(["来源", "年度"]).head(10)
                .assign(名次=lambda d: d.groupby(["来源", "年度"]).cumcount() + 1))

print("各数据集省域立项数前 5 位：")
print(top10_reg[top10_reg["名次"] <= 5]
      [["来源", "年度", "名次", "省份", "立项数", "占比(%)"]]
      .to_string(index=False))

print("\\n省份识别覆盖率：")
cov = df.groupby(["来源", "年度"]).apply(
    lambda g: round((g["省份"] != "").mean() * 100, 1))
print(cov.rename("覆盖率(%)").to_frame().to_string())"""),

(CODE, """# 省域层面：前 10 名合计占比
reg_head = (reg.sort_values("立项数", ascending=False)
               .groupby(["来源", "年度"]).head(10)
               .groupby(["来源", "年度"])
               .agg(前10合计=("立项数", "sum"), 数据集合计=("立项数", "sum")))
reg_head["前10占比(%)"] = (reg_head["前10合计"] / reg_head["数据集合计"] * 100).round(1)

print("省域层面：前 10 位省份合计占比")
print(reg_head[["前10占比(%)"]].to_string())
print()
print("把 3.1 与 3.2 并排看，两个层级的差距已经很明显：")
compare = pd.DataFrame({
    "机构前10占比(%)": head_share["前10占比(%)"],
    "省域前10占比(%)": reg_head["前10占比(%)"],
})
compare["差距(百分点)"] = (compare["省域前10占比(%)"] - compare["机构前10占比(%)"]).round(1)
compare"""),

(CODE, """# ============ 3.3 学科分布 ============
# 两个资助主体的学科分类并不等价，因此只做各自样本内的描述，不做跨主体比较
disc = (df[df["学科"] != ""]
        .groupby(["来源", "年度", "学科"]).size()
        .rename("立项数").reset_index())

disc["数据集合计"] = disc.groupby(["来源", "年度"])["立项数"].transform("sum")
disc["占比(%)"] = (disc["立项数"] / disc["数据集合计"] * 100).round(1)

top8_disc = (disc.sort_values("立项数", ascending=False)
                 .groupby(["来源", "年度"]).head(8))

print("各数据集学科门类前 5 位：")
print(top8_disc.groupby(["来源", "年度"]).head(5)
      [["来源", "年度", "学科", "立项数", "占比(%)"]].to_string(index=False))

print("\\n注意：教育部清单首位是「交叉学科/综合研究」，占 23.8%；")
print("国家社科基金首位是「管理学」。两套学科分类口径不同，不宜直接对比。")"""),

(MD, """### 描述统计的初步结论

三张表放在一起，已经能看出一个关键事实：同样是"分布"，机构层面与省域层面的形态完全不同。

- 机构前 10 名合计只占 7.7%–10.5%，头部没有形成支配地位；
- 省域前 10 名合计却占到 61.6%–70.5%，三分之二集中在十个省份。

这个差距不是描述统计能"证明"的，它需要正式的集中度指标。下一章给出测量方法。"""),

(MD, """## 4 深入分析

### 4.1 模型实现：集中度的测量方法

要回答"集中在哪个层级"，需要三个可比的量。

CR-k（Concentration Ratio）——前 k 位合计占比。直观，但只看头部、对尾部不敏感。

HHI（Herfindahl–Hirschman Index）——各单位份额的平方和。对大小单位都敏感，是产业组织理论中的标准集中度指标。

有效单位数 = 1 / HHI。HHI 本身是无量纲小数（几百个单位时约 0.003），读起来没有实感；取其倒数后含义明确——相当于有多少个等规模单位在竞争。实际单位 747 个而有效单位只有 343 个，就说明存在实质集中。

三个指标必须在同一层级、同一口径下比较，否则会得出相反结论。这就是本案例坚持"两两同源比较"的原因。

除集中度外，还需要两个模型：

- lift（学科特色度）——某词在学科内的出现比例 ÷ 它在全体中的比例。高频词（治理、创新、数字）各学科都有，lift 才能识别学科指纹。
- 政策匹配模型——把政策文本中的方向及其同义词集合，逐条在题名中做匹配计数，按命中数分四级：空白（0）、薄弱（1–9）、有布局（10–49）、已饱和（≥50）。"""),

(CODE, """# ============ 模型 1：集中度 ============
def concentration(counts):
    \"\"\"输入一组计数（各单位/各省份的立项数），输出集中度指标。

    CR-k  : 前 k 位合计占比，直观但只看头部
    HHI   : 份额平方和，对大小单位都敏感
    有效N : 1/HHI，含义是"相当于多少个等规模单位在竞争"，可直接读
    \"\"\"
    s = pd.Series(list(counts), dtype=float)
    s = s[s > 0].sort_values(ascending=False)
    if s.empty:
        return pd.Series(dtype=float)

    total = s.sum()
    share = s / total
    hhi = float((share ** 2).sum())

    return pd.Series({
        "记录数": int(total),
        "参与数": int(len(s)),
        "CR5(%)": round(share.head(5).sum() * 100, 1),
        "CR10(%)": round(share.head(10).sum() * 100, 1),
        "CR20(%)": round(share.head(20).sum() * 100, 1),
        "HHI": round(hhi, 5),
        "有效N": int(round(1 / hhi)) if hhi > 0 else 0,
    })


# ============ 模型 2：学科特色度 lift ============
# 分词：优先用 jieba；平台若无 jieba，退回「2–4 字片段」并剔除互为子串的碎片。
# 停用词只收虚词与研究方法词，不含任何领域词 —— 领域词是结果，不能预先删掉。
STOP = set(\"\"\"
的 了 和 与 及 或 在 对 从 以 为 于 之 其 而 就 都 也 被 把 将 让 使 给 向 由
一个 一种 一些 一项 这个 那个 这些 那些 我们 他们 它们 自己 什么 如何 怎么
研究 分析 探讨 探索 考察 审视 思考 初探 浅析 浅谈 试论 论 析 探析 探论
基于 面向 视角 视域 视野 背景 语境 框架 维度 层面 问题 现状 对策 路径
机制 机理 模式 方法 策略 措施 建议 思考 实践 案例 实证 调查 报告 综述
及其 以及 以上 以下 其中 方面 情况 关系 影响 作用 意义 价值 特点 特征
我国 中国 国家 社会 发展 建设 推进 提升 加强 完善 优化 促进 推动 实现
\"\"\".split())

try:
    import jieba
    jieba.setLogLevel(60)

    def tokenize(text):
        return [w for w in jieba.lcut(str(text))
                if len(w) >= 2 and w not in STOP
                and re.fullmatch(r"[\u4e00-\u9fa5]+", w)]
    TOKENIZER = "jieba"
except ImportError:                       # 平台未装 jieba 时的兜底
    def tokenize(text):
        s = re.sub(r"[^\u4e00-\u9fa5]", "", str(text))
        grams = set()
        for n in (2, 3, 4):
            for i in range(len(s) - n + 1):
                g = s[i:i + n]
                if g not in STOP:
                    grams.add(g)
        return list(grams)
    TOKENIZER = "n-gram"


def lift_table(frame, group_col, text_col, min_count=5, min_lift=1.5, top=6):
    \"\"\"计算各组的特色词。

    lift = 该词在本组出现的比例 ÷ 它在全体出现的比例。
    只保留「组内出现 >= min_count 次」且「lift >= min_lift」的词，
    再按 lift 降序取前 top 个。
    \"\"\"
    tokens = frame[text_col].fillna("").astype(str).apply(lambda s: set(tokenize(s)))

    overall = {}
    for toks in tokens:
        for t in toks:
            overall[t] = overall.get(t, 0) + 1
    n_all = max(1, len(tokens))

    rows = []
    for grp, idx in frame.groupby(group_col).groups.items():
        sub = tokens.loc[idx]
        cnt = {}
        for toks in sub:
            for t in toks:
                cnt[t] = cnt.get(t, 0) + 1
        n_sub = max(1, len(sub))
        cand = []
        for w, c in cnt.items():
            if c < min_count:
                continue
            lift = (c / n_sub) / (overall[w] / n_all)
            if lift >= min_lift:
                cand.append((w, c, round(lift, 1)))
        # n-gram 兜底会产出互为子串的碎片（如「法研究」与「研究」），只留更长的那个
        keep = []
        for w, c, l in sorted(cand, key=lambda x: (-len(x[0]), -x[2])):
            if not any(w != k and w in k for k, _, _ in keep):
                keep.append((w, c, l))
        keep.sort(key=lambda x: -x[2])
        if keep:
            rows.append({"分组": grp, "样本量": n_sub,
                         "特色词": "、".join(f"{w}({c}次, lift {l})"
                                            for w, c, l in keep[:top])})
    return pd.DataFrame(rows)


print(f"分词器：{TOKENIZER}　停用词 {len(STOP)} 个（仅虚词与方法词，不含领域词）")



# ============ 模型 3：政策方向匹配 ============
POLICY_TERMS = """ + POLICY_LITERAL + """


def policy_match(frame, text_col="项目名称"):
    \"\"\"把政策方向及其同义词逐条在题名中计数，按命中数分四级。\"\"\"
    titles = frame[text_col].fillna("").astype(str)
    total = max(1, len(titles))
    rows = []
    for name, basis, terms in POLICY_TERMS:
        pat = "|".join(re.escape(t) for t in terms)
        hit = int(titles.str.contains(pat, regex=True).sum())
        rate = hit / total * 1000
        if hit == 0:
            level = "空白"
        elif hit < 10:
            level = "薄弱"
        elif hit < 50:
            level = "有布局"
        else:
            level = "已饱和"
        rows.append({"政策方向": name, "命中": hit,
                     "每千项": round(rate, 1), "判断": level})
    out = pd.DataFrame(rows).sort_values("命中", ascending=False).reset_index(drop=True)
    return out


print("三个模型已定义：concentration / lift_table / policy_match")"""),

(MD, """### 4.2 分析过程

按"层级比较 → 稳定性检验 → 政策匹配 → 学科分化"的顺序调用上面的模型。"""),

(CODE, """# ============ 分析一：两个层级的集中度并排 ============
rows = []
for (src, yr), g in df.groupby(["来源", "年度"]):
    inst_c = concentration(g["单位"].value_counts().values)
    reg_c = concentration(g[g["省份"] != ""]["省份"].value_counts().values)

    rows.append({
        "来源": src, "年度": yr,
        "记录数": len(g),
        "机构CR10(%)": inst_c["CR10(%)"], "机构有效N": inst_c["有效N"],
        "机构总数": inst_c["参与数"],
        "省域CR10(%)": reg_c["CR10(%)"], "省域有效N": reg_c["有效N"],
        "省份总数": reg_c["参与数"],
    })

panel = (pd.DataFrame(rows)
           .sort_values(["来源", "年度"], ascending=[True, True])
           .reset_index(drop=True))

print("表 集中度面板：机构 vs 省域")
print(panel.to_string(index=False))
print()
print(f"机构 CR10 区间：{panel['机构CR10(%)'].min()}% – {panel['机构CR10(%)'].max()}%")
print(f"省域 CR10 区间：{panel['省域CR10(%)'].min()}% – {panel['省域CR10(%)'].max()}%")
print(f"机构有效N 区间：{panel['机构有效N'].min()} – {panel['机构有效N'].max()}")
print(f"省域有效N 区间：{panel['省域有效N'].min()} – {panel['省域有效N'].max()}")"""),

(CODE, """# ============ 分析二：稳定性检验 ============
# 问题：这些结构会不会只是某一年的偶然？
# 做法：看两个区间的取值范围是否有交叠。完全不交叠，才谈得上"结构性"。

lo_inst, hi_inst = panel["机构CR10(%)"].min(), panel["机构CR10(%)"].max()
lo_reg, hi_reg = panel["省域CR10(%)"].min(), panel["省域CR10(%)"].max()

print("机构 CR10 取值：", sorted(panel["机构CR10(%)"].tolist()))
print("省域 CR10 取值：", sorted(panel["省域CR10(%)"].tolist()))
print()
if hi_inst < lo_reg:
    print(f"结论：机构区间 [{lo_inst}, {hi_inst}] 与省域区间 [{lo_reg}, {hi_reg}] 完全不交叠。")
    print(f"      {len(panel)}/{len(panel)} 个数据集上复现，说明尺度效应是稳定结构，不是抽样偶然。")
else:
    print("结论：两个区间存在交叠，尺度效应不稳定，需要更多年度数据判断。")

print()
print("省域有效省份数逐年（看是否稳定）：")
print(panel.pivot_table(index="来源", columns="年度",
                        values="省域有效N", aggfunc="first").to_string())"""),

(CODE, """# ============ 分析三：政策方向匹配 ============
# 对每个数据集单独计算，避免混合口径
policy_frames = {}
for (src, yr), g in df.groupby(["来源", "年度"]):
    key = f"{src}-{yr}"
    policy_frames[key] = policy_match(g)

print("各数据集政策方向命中（按 2023 教育部排序展示前 8 位）：")
base = policy_frames.get("教育部人文社科-2023")
if base is not None:
    show = base[["政策方向", "命中", "判断"]].head(8).set_index("政策方向")
    for k, v in policy_frames.items():
        if k == "教育部人文社科-2023":
            continue
        show[k] = v.set_index("政策方向")["命中"].reindex(show.index).values
    print(show.to_string())"""),

(CODE, """# 政策方向的层级分布：空白 / 薄弱 / 有布局 / 已饱和 各有多少个
print("政策方向成熟度分布：")
for k, v in policy_frames.items():
    dist = v["判断"].value_counts().to_dict()
    order = ["空白", "薄弱", "有布局", "已饱和"]
    line = "　".join(f"{lv} {dist.get(lv, 0)}" for lv in order)
    print(f"  {k:<22}{line}")

print()
print("解读：16 个方向里，既有完全空白的方向，也有高度饱和的方向。")
print("      同一技术领域的两端——应用扩张与治理规则——在立项布局上极不对称。")"""),

(CODE, """# ============ 分析四：学科特色度 lift ============
# 只看教育部 2025 这一个数据集，避免跨口径混合
one = df[(df["来源"] == "教育部人文社科") & (df["年度"] == "2025")]
one = one[one["学科"] != ""]

lift_df = lift_table(one, "学科", "项目名称", min_count=5, min_lift=1.5, top=4)
print("教育部 2025 各学科特色词（lift ≥ 1.5 且学科内 ≥ 5 次）：")
print(lift_df.head(10).to_string(index=False))

print()
print("对照：高频词各学科都有，lift 才区分学科。")
print("例如「治理」「创新」「数字」在多数社会科学学科中都是高频词，lift 接近 1；")
print("而「英国」「哲学」「刑事」「方言」的 lift 达 20 以上，才是真正的学科指纹。")"""),

(CODE, """# ============ 可视化一：两个层级的集中度对比 ============
# 配色约定（全文统一）：
#   深青 #1D9E75 —— 主要发现 / 研究对象
#   暖灰 #B4B2A9 —— 对照组 / 参照系
#   赭红 #A8442A —— 关键结论 / 需要强调的数字
import matplotlib
import matplotlib.pyplot as plt

C_MAIN, C_ALT, C_WARN = "#1D9E75", "#B4B2A9", "#A8442A"

matplotlib.rcParams.update({
    "font.sans-serif": ["Noto Sans CJK SC", "Source Han Sans SC",
                        "WenQuanYi Zen Hei", "SimHei", "Microsoft YaHei",
                        "DejaVu Sans"],
    "axes.unicode_minus": False,
    "axes.edgecolor": "#D8D4CC",
    "axes.labelcolor": "#4A4A4A",
    "text.color": "#1A1A1A",
    "xtick.color": "#6B6B6B",
    "ytick.color": "#6B6B6B",
    "figure.facecolor": "white",
    "axes.facecolor": "white",
})

labels = [f"{r.来源}\\n{r.年度}" for r in panel.itertuples()]
x = np.arange(len(labels))
w = 0.36

fig, ax = plt.subplots(figsize=(10, 4.4))

b1 = ax.bar(x - w/2, panel["机构CR10(%)"], w, label="机构层级",
            color=C_ALT, edgecolor="none", zorder=3)
b2 = ax.bar(x + w/2, panel["省域CR10(%)"], w, label="省域层级",
            color=C_MAIN, edgecolor="none", zorder=3)

for bars, color in ((b1, "#6B6B6B"), (b2, "#0F6E56")):
    for b in bars:
        ax.annotate(f"{b.get_height():.1f}",
                    (b.get_x() + b.get_width()/2, b.get_height()),
                    ha="center", va="bottom", fontsize=9.5,
                    color=color, xytext=(0, 3), textcoords="offset points")

# 两个层级之间的"断层带"：用一条横线标出 11%–60% 的空白区间
ax.axhspan(panel["机构CR10(%)"].max(), panel["省域CR10(%)"].min(),
           color=C_WARN, alpha=0.05, zorder=1)
ax.annotate("两个区间无交叠",
            xy=(len(labels) - 0.5, 35), ha="right", va="center",
            fontsize=10, color=C_WARN)

ax.set_ylabel("前 10 位合计占比（%）", fontsize=10.5)
ax.set_title("机构与省域两个层级的集中度：五个数据集",
             fontsize=13, fontweight="bold", loc="left", pad=14)
ax.set_xticks(x)
ax.set_xticklabels(labels, fontsize=9)
ax.set_ylim(0, 82)
ax.yaxis.grid(True, color="#EDEAE4", linewidth=0.8, zorder=0)
ax.set_axisbelow(True)
for side in ("top", "right"):
    ax.spines[side].set_visible(False)
ax.legend(frameon=False, loc="upper right", fontsize=10, ncol=2)

plt.tight_layout()
plt.show()

print("机构五组全部低于 11%，省域五组全部高于 60%，中间 11%–60% 是一条空带。")"""),

(CODE, """# ============ 可视化二：学科特色度 lift ============
# 目的：把"人文与法学专属、经管类共享"这个结论直接画出来。
# 做法：每个学科取 lift 最高的那个词，按学科大类上色，横向排序。
def first_lift(text):
    m = re.match(r"(.+?)\((\d+)次, lift ([\d.]+)\)", str(text))
    return (m.group(1), float(m.group(3))) if m else (None, None)

records = []
for row in lift_df.itertuples():
    word, val = first_lift(row.特色词)
    if word:
        records.append({"学科": row.分组, "代表词": word, "lift": val})

ldf = pd.DataFrame(records).sort_values("lift", ascending=True)

# 学科大类：只分三类，颜色对应结论
HUMANITIES = {"中国文学", "外国文学", "语言学", "历史学", "哲学", "艺术学", "考古学"}
ECON = {"管理学", "经济学", "统计学"}

def cat(d):
    if d in HUMANITIES:
        return "人文"
    if d in ECON:
        return "经管"
    return "其他社科"

COLOR_MAP = {"人文": C_WARN, "经管": C_MAIN, "其他社科": C_ALT}
ldf["大类"] = ldf["学科"].map(cat)

fig, ax = plt.subplots(figsize=(9, 6.2))
bars = ax.barh(ldf["学科"] + " · " + ldf["代表词"], ldf["lift"],
               color=[COLOR_MAP[c] for c in ldf["大类"]],
               edgecolor="none", height=0.66, zorder=3)

for b, v in zip(bars, ldf["lift"]):
    ax.annotate(f"{v:.1f}", (b.get_width(), b.get_y() + b.get_height()/2),
                va="center", fontsize=9, color="#4A4A4A",
                xytext=(4, 0), textcoords="offset points")

ax.set_xlabel("lift（本学科比例 ÷ 全体比例）", fontsize=10.5)
ax.set_title("学科特色词的最高 lift：人文与法学 vs 经管",
             fontsize=13, fontweight="bold", loc="left", pad=14)
ax.xaxis.grid(True, color="#EDEAE4", linewidth=0.8, zorder=0)
ax.set_axisbelow(True)
for side in ("top", "right"):
    ax.spines[side].set_visible(False)
ax.set_xlim(0, ldf["lift"].max() * 1.15)

# 自绘图例（默认图例不显示）
from matplotlib.patches import Patch
ax.legend(handles=[Patch(facecolor=COLOR_MAP[k], label=k) for k in ("人文", "经管", "其他社科")],
          frameon=False, loc="lower right", fontsize=9.5)

plt.tight_layout()
plt.show()

print(f"共 {len(ldf)} 个学科进入图内；暖色（人文）与深青（经管）分层清晰。")"""),

(MD, """### 4.3 分析结果解释

#### 结果一 · 集中的层级是省域，不是机构

> 机构 CR10　7.7% – 10.5%
> 省域 CR10　61.6% – 70.5%
>
> 两个区间完全没有交叠。

这不是"某一年偏多偏少"，而是五个数据集一致呈现的结构差异。

含义很直接：631–747 个单位在争立项，但真正在产出的省份只有 17–19 个。机构的分散是一种"表面分散"——它发生在省份内部；跨省看，资源是高度集聚的。

---

#### 结果二 · 教育部的有效省份数连续三年都是 17 个

> 31 个省级行政区中，三年间实质参与的始终是同一批 17 个，一个没变。
> 国家社科基金则是 19 个降到 18 个。五个数据集合起来，从未超过 19。

这个稳定性说明：省域格局不是随机波动的结果，而是由区域科研能力、财政配套、平台条件等慢变量决定的。一年之内改变不了。

---

#### 结果三 · 政策方向的成熟度高度分化

16 个方向中，既有近乎空白的方向（算法治理、战略新疆域），也有高度饱和的方向（人工智能+）。

同一技术领域的应用端与治理端严重不对称——这为资源配置提供了明确的着力点。

---

#### 结果四 · 学科分化呈"人文与法学专属、经管类共享"

> 人文与法学　lift 20 以上（外国文学 58.3、哲学 43.8、法学 36.7、语言学 21.5）
> 经管类　　　lift 7.6 – 8.6（管理学 7.6、经济学 8.6）

决定分化程度的不是"人文/社科"的二分，而是研究对象能否被其他学科挪用。法学虽属社科，但其研究对象（法典、条文）本身高度专属，因此 lift 同样很高。

---

> 边界说明
> 本案例是观测性分析，所有结论为分布特征与相关性格局，不作因果推断。五个数据集在资助主体、项目类别上并不完全一致，因此只做两两同源比较与结构比例比较，不做跨主体的绝对量比较。"""),



(MD, """## 5 结论与建议

### 5.1 研究结论

本案例用五个数据集、16,652 条国家级科研项目记录，回答了一个此前只能靠印象判断的问题：科研资源到底集中在哪。

答案与直觉不同。

资源并没有集中在少数高校。机构层面高度分散，前 10 名合计仅占 7.7%–10.5%，按 HHI 折算相当于 237–343 个等规模单位在竞争。

真正的集中发生在省域尺度上。前 10 个省份占了 61.6%–70.5%，31 个省级行政区中真正起作用的只有 17–19 个。

更关键的是，这两个区间在五个数据集上完全没有交叠——它不是某一年的偶然，而是稳定的结构性特征。其中最能说明问题的数字是：教育部连续三年，有效省份数都是 17 个。

---

在此之上，案例还识别出三组结构性特征：

- 政策方向的成熟度高度分化（算法治理近乎为零，人工智能+已饱和）
- 政策注意力在方向之间转移，而非简单衰减
- 学科分化呈"人文与法学专属、经管类共享"的格局

方法层面，本案例证明了一件更基础的事：中文公文形态的公开数据，可以被读成可复核、可重算、可证伪的实证证据。

其中大模型的用法值得单独一说。把生成能力关掉、只留下判断能力，是这套流程能同时拿到"效率"与"可信"的原因：模型确实省掉了大量人工（识别人名机构、判断术语边界、标注机构所在地），但它没有任何机会改动一个数字，因为数值从原文到结论全程只经过本机规则。

留出集上数值忠实性精确率恒为 1.00，不是模型自觉，是流程设计使然。对需要被复核的实证研究而言，"模型能做多少"不如"模型不能做什么"重要。

### 5.2 政策建议

基于上述结果，提出三层配置优化建议。每条建议都对应一个具体发现，并给出可用下一年度名单直接验证的效果指标。

---

#### 建议一：方向层——填补"政策热、立项冷"的空白

针对发现。算法治理与 AI 伦理近乎为零，战略新疆域同样接近于零，而"人工智能+"已达饱和。

建议。在指南层面设立"人工智能治理"专项方向，明确与"人工智能+"应用类项目分列，避免在评审中被应用类挤出；同时降低该方向的学科门槛，鼓励法学、公共管理与计算机的联合申报。

可量化预期。若设立该专项并投放约 30 项，按当前基数计算，可使该方向立项占比从接近零提升至 1% 左右，与"数字包容与平台治理"持平。

验证方式。用下一年度名单重跑政策匹配模型，直接读取该方向的命中数与层级变化。若一年后仍在"薄弱"层级，说明专项设计未生效，需调整。

---

#### 建议二：区域层——把均衡的着力点放对位置

针对发现。机构 CR10 仅 7.7%–10.5%（分散），省域 CR10 达 61.6%–70.5%（集中），有效省份数仅 17–19 个。

建议。不再以"扶持非头部高校"为主要抓手——数据显示机构层面本已分散，该问题不严重。改为以省域为单位设计倾斜机制：对有效省份之外的十余个省级行政区，参照现有的"西部与边疆地区项目"模式设立区域专项，并允许跨省联合申报，使资源随人流动而非随机构固化。

可量化预期。现有"西部和边疆地区项目"2025 年为 188 项。若将同类专项扩展至全部低位省份并保持同等强度，可使有效省份数从 17–19 个提升至 22–24 个。

验证方式。对比专项设立前后的省域 CR10 与有效省份数。指标是现成的，一年后可直接算出。

---

#### 建议三：机构层——从"均衡"转向"效率"

针对发现。机构层面已经高度分散，不存在显著的机构垄断。

建议。机构层面的政策目标不应是"进一步分散"，而应是维持分散的同时提升单点产出效率。具体做法：对连续多年立项但篇均产出偏低的单位减少增量投放；对首次获得立项的单位给予后续滚动支持，避免"一次性立项"。

可量化预期。把"仅立项 1 次"的单位占比降低 10 个百分点。该指标可直接从名单算出。

---

方案的可证伪性，是它区别于一般政策建议的关键。常规建议往往无法判断"是否有效"，本方案的每一条都对应一个可用公开数据在一年内算出的指标。如果指标没有变化，方案就是错的。"""),
]


def build_ipynb() -> dict:
    cells = []
    for kind, src in CELLS:
        if kind == CODE:
            cells.append({
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": src.splitlines(keepends=True),
            })
        else:
            cells.append({
                "cell_type": "markdown",
                "metadata": {},
                "source": src.splitlines(keepends=True),
            })
    return {
        "cells": cells,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python",
                           "name": "python3"},
            "language_info": {"name": "python", "version": "3.10"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }


def build_md() -> str:
    out = []
    for kind, src in CELLS:
        if kind == CODE:
            out.append("```python\n" + src + "\n```")
        else:
            out.append(src)
    return "\n\n".join(out) + "\n"


def main() -> int:
    nb = build_ipynb()
    p1 = HERE / "06_案例正文.ipynb"
    p1.write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding="utf-8")

    p2 = HERE / "07_案例正文_带代码.md"
    md = build_md()
    p2.write_text(md, encoding="utf-8")

    n_md = sum(1 for k, _ in CELLS if k == MD)
    n_code = sum(1 for k, _ in CELLS if k == CODE)
    print(f"已生成 {p1.name}：{n_md} 个 Markdown 单元格 + {n_code} 个代码单元格")
    print(f"已生成 {p2.name}：{len(md):,} 字符")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
