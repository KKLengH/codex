# DOCVIZ

**中文文档分析工具。** 上传 PDF / Word / Excel / CSV / Markdown，得到一份可离线打开、可直接分享的单文件中文 HTML 分析报告。

**A local analyzer for Chinese documents.** Upload a PDF, Word, Excel, CSV, or Markdown file and get one self-contained HTML report you can open offline and send as a single file.

**架构：模型读懂，规则别骗人。** 语义判断可以交给可选的大模型；抽到的每个数字必须在原文里逐字出现，否则整条丢弃；图表类型由本地规则决定，模型只说「看什么」，不说「画什么」。不配置 API Key 时自动退回纯规则，能力会降，但不会编造数字。

**The model may read. Local rules refuse to invent.** An optional OpenAI-compatible LLM can judge subject, table meaning, and what a document is about. Every number in the report must appear verbatim in the source, or that claim is dropped. Chart type stays local. With no API key the pipeline falls back to rules.

This repository is the runnable source, tests, demo inputs, pre-generated reports, and competition case materials. It does not include API keys, generated `outputs/`, or the large held-out document corpora. Evaluation scripts and written results under `tests/eval/` are here; the raw corpus folders are not.

---

## English

### What it does

DOCVIZ is a single-document pipeline for Chinese public and business documents: statistical bulletins, grant rosters, contracts, news, spreadsheets, and financial reports.

A report has three kinds of content:

1. **What the document actually says.** Key-fact cards (label, value, and a quote from the source). A blank in a contract template is marked「待填写」instead of being treated as a real figure.
2. **Charts discovered from the content.** The system rebuilds the text into record sets, tries several analytical views, and keeps only the ones that clear a significance gate. A financial table and a grant roster do not get the same charts.
3. **An explicit failure when it cannot measure anything.** If no checkable facts are found, the report says so at the top instead of filling the page with generic text-statistics charts.

The optional LLM is any OpenAI-compatible endpoint (the example config lists DeepSeek model names). It is not required. Chart rendering uses a vendored copy of ECharts, inlined into the HTML, so the finished report does not need a network connection.

### Sample reports and inputs in this tree

GitHub shows HTML as source. Download a report, or clone the repo, and open it in a browser. Charts and data are inlined.

**Pre-generated analysis reports** in [`现场演示/`](现场演示):

| File | What it shows |
| --- | --- |
| [`3_国社科名单_预生成报告.html`](现场演示/3_国社科名单_预生成报告.html) | 2023 National Social Science Fund roster (128-page PDF → record set and charts) |
| [`4_臻宝科技三季报_预生成报告.html`](现场演示/4_臻宝科技三季报_预生成报告.html) | A listed-company quarterly report |
| [`教育部2024全景.html`](现场演示/教育部2024全景.html) | Merged 2024 Ministry of Education humanities grants |
| [`教育部2024_经管类专项.html`](现场演示/教育部2024_经管类专项.html) | Economics and management subset |
| [`教育部2024_vs_2025.html`](现场演示/教育部2024_vs_2025.html) | Year-over-year comparison |
| [`年度对比_2023_vs_2024.html`](现场演示/年度对比_2023_vs_2024.html) | 2023 vs 2024 |
| [`年度对比_三年趋势.html`](现场演示/年度对比_三年趋势.html) | Three-year trend |

The same folder has the source PDFs used in the live demo ([`2023年国家社科基金年度项目立项名单.pdf`](现场演示/2023年国家社科基金年度项目立项名单.pdf), [`臻宝科技_2026三季报.pdf`](现场演示/臻宝科技_2026三季报.pdf)) and the speaker notes ([`0_一页纸.md`](现场演示/0_一页纸.md), [`1_逐字稿.md`](现场演示/1_逐字稿.md)).

**Inputs you can analyze yourself** are in [`demo_docs/`](demo_docs). [`演示清单.md`](demo_docs/演示清单.md) is the run sheet.

| File | Shape |
| --- | --- |
| [`02_高校立项名单.md`](demo_docs/02_高校立项名单.md) | Grant roster in Markdown |
| [`03_劳动合同.md`](demo_docs/03_劳动合同.md) | Contract clauses, including blank template fields |
| [`04_科技报道.md`](demo_docs/04_科技报道.md) | Narrative article with no table |
| [`05_财务数据.xlsx`](demo_docs/05_财务数据.xlsx) | Excel with multi-row headers and percents |
| [`06_立项名单.csv`](demo_docs/06_立项名单.csv) | CSV (encoding and delimiter detection) |
| [`01_统计公报.md`](demo_docs/01_统计公报.md) | Long statistical bulletin |
| [`08_半年报.pdf`](demo_docs/08_半年报.pdf) | Multi-page financial PDF |
| [`09_立项统计表_结构化.docx`](demo_docs/09_立项统计表_结构化.docx) | Structured Word table |

The scanned-PDF samples (`demo_docs/07_扫描件.pdf`, `tests/eval/scanned_sample.pdf`) are not in this repository. OCR remains an optional extra (`requirements-ocr.txt`); it is not demonstrated by a bundled scan.

**Competition case** in [`参赛材料/`](参赛材料): the written case ([`04_案例分析报告.html`](参赛材料/04_案例分析报告.html), [`05_案例正文.md`](参赛材料/05_案例正文.md)), the scoring map ([`02_参赛方案与评分对应.html`](参赛材料/02_参赛方案与评分对应.html)), and cleaned public grant tables under [`参赛材料/数据集/`](参赛材料/数据集).

Longer design notes live in [`docs/项目介绍.md`](docs/项目介绍.md), [`docs/LLM_FIRST_ARCHITECTURE.md`](docs/LLM_FIRST_ARCHITECTURE.md), and [`site/index.html`](site/index.html).

### Install and run

Python 3.10 or newer. No database and no Docker.

**Windows:** double-click [`启动.bat`](启动.bat). The first run creates `.venv`, installs dependencies, copies `config.example.json` to `config.json` if needed, and opens `http://127.0.0.1:8770`. Details: [`安装说明.md`](安装说明.md).

**macOS:** double-click [`启动.command`](启动.command), or see [`安装说明-macOS.md`](安装说明-macOS.md).

**Any platform:**

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
# optional OCR, about 80 MB:
# pip install -r requirements-ocr.txt

cp config.example.json config.json   # local only; never commit this file

python app.py                                      # http://127.0.0.1:8770
python cli.py report demo_docs/03_劳动合同.md -o 报告.html
python cli.py json  demo_docs/06_立项名单.csv -o 结果.json
```

Drag a file onto the page. The report is also written under `outputs/` (gitignored).

To turn the LLM on, edit the local `config.json` or set environment variables. Leave the key empty to stay on rules.

```bash
DOCVIZ_LLM_ENABLED=1
DOCVIZ_LLM_BASE_URL=https://api.example.com/v1
DOCVIZ_LLM_API_KEY=sk-your-key
DOCVIZ_LLM_MODEL=deepseek-chat
```

`config.example.json` has empty `api_key` fields and public model-name presets only. Do not commit `config.json`.

The project’s own timing notes (see the Chinese section below) put a short document at a few seconds and a 186-page financial PDF at a few minutes when table parsing and fact extraction both run. Token cost is printed at the top of a report when an LLM was used.

### Architecture

```mermaid
flowchart LR
  upload[Upload] --> extract[Extractors]
  extract --> facts[Record sets]
  facts --> nlp[Chinese NLP]
  facts --> llm[Optional LLM]
  nlp --> plan[Chart planner]
  llm --> plan
  plan --> html[Single-file HTML]
```

| Layer | Code | Job |
| --- | --- | --- |
| Extract | `docviz/extractors/` | Magic-byte format detection, then PDF (PyMuPDF, pypdf fallback), DOCX, XLSX, CSV/TSV, Markdown. Failures return a Chinese reason and a next step. |
| Facts | `docviz/planner/records.py`, `textrecords.py` | Four channels into one record-set model: real tables, pipe-aligned text, sentence triples (subject, measure, number), and a text-as-data fallback when there is no table. |
| NLP | `docviz/nlp/`, `docviz/analyzers/` | Segmentation, keywords, phrases, entities, sentiment, readability, topics, timeline. Roster-specific passes live in `roster_*.py`. |
| Optional LLM | `docviz/analyzers/llm_*.py` | Subject resolution, table reading, extraction, narration. Outputs are checked locally. A number that is not in the source is discarded. |
| Charts | `docviz/planner/findings.py`, `chartspec.py` | Views such as composition, ranking, trend, cross-tab, distribution, concentration, contrast, and co-occurrence. Weak or redundant views are dropped. The model does not pick the chart type. |
| Report | `docviz/report/` | Jinja template plus `report.js` and vendored ECharts, inlined into one HTML file. |

The same split is written up, with the failure cases that forced it, in [`docs/项目介绍.md`](docs/项目介绍.md) and [`docs/LLM_FIRST_ARCHITECTURE.md`](docs/LLM_FIRST_ARCHITECTURE.md). Those notes state a numeric-faithfulness check of 1.00 on the project’s own labeled sets: a reported number had to be findable verbatim in the source. The raw held-out files are not in this tree; the write-ups are under `tests/eval/`.

### Tests

Most checks are plain scripts, not a pytest suite:

```bash
python tests/test_csv.py
python tests/test_xlsx.py
python tests/test_tables.py
python tests/test_llm_required.py
```

`tests/verify_report.py` opens a generated HTML file in headless Chrome and checks that canvases actually painted.

### Where to read next

| Path | Contents |
| --- | --- |
| `app.py`, `cli.py` | Web service and command-line entry points |
| `docviz/` | Pipeline, extractors, planner, analyzers, report, web UI |
| `demo_docs/` | Sample inputs |
| `现场演示/` | Pre-generated reports and demo script |
| `参赛材料/` | Competition case and cleaned public tables |
| `docs/` | Architecture, evaluation notes, design postmortems |
| `使用说明.md`, `安装说明.md` | Operator guides in Chinese |

The rest of this file is the original Chinese reference: formats, chart rules, configuration, and layout. It is the working manual; the English section above is the map.

---

## 中文

上传 PDF / Word / Excel / CSV / Markdown，输出一份可离线打开、可直接分享的中文分析报告（单文件 HTML）。

**架构：模型读懂，规则别骗人。**

- **语义判断交给大模型**：谁是主体、这张表在说什么、这份文档该看什么
- **数值必须过本地校验**：抽到的每个数都要在原文里逐字找到，找不到就丢弃
- **图表选型留在本地**：模型只说「看什么」，不说「画什么」（九道伪图闸门）
- **不配 API Key 也能用**：自动退回纯规则，能力会降但不出错
- **单文件报告**：图表库与数据内联，双击即开

### 仓库里可以打开的样例

浏览器直接打开 HTML。GitHub 页面里看到的是源码，克隆或下载后双击即可看图。

**预生成报告**（[`现场演示/`](现场演示)）：

- [`3_国社科名单_预生成报告.html`](现场演示/3_国社科名单_预生成报告.html) — 2023 年国家社科基金立项名单
- [`4_臻宝科技三季报_预生成报告.html`](现场演示/4_臻宝科技三季报_预生成报告.html) — 上市公司三季报
- [`教育部2024全景.html`](现场演示/教育部2024全景.html)、[`教育部2024_经管类专项.html`](现场演示/教育部2024_经管类专项.html)、[`教育部2024_vs_2025.html`](现场演示/教育部2024_vs_2025.html)
- [`年度对比_2023_vs_2024.html`](现场演示/年度对比_2023_vs_2024.html)、[`年度对比_三年趋势.html`](现场演示/年度对比_三年趋势.html)

现场讲稿：[`0_一页纸.md`](现场演示/0_一页纸.md)、[`1_逐字稿.md`](现场演示/1_逐字稿.md)、[`演示操作清单.md`](现场演示/演示操作清单.md)。

**可亲自跑的输入**在 [`demo_docs/`](demo_docs)，说明见 [`演示清单.md`](demo_docs/演示清单.md)：

| 文件 | 形态 |
| --- | --- |
| [`02_高校立项名单.md`](demo_docs/02_高校立项名单.md) | 名单 |
| [`03_劳动合同.md`](demo_docs/03_劳动合同.md) | 条款，含待填写空位 |
| [`04_科技报道.md`](demo_docs/04_科技报道.md) | 无表格的叙述 |
| [`05_财务数据.xlsx`](demo_docs/05_财务数据.xlsx) | Excel |
| [`06_立项名单.csv`](demo_docs/06_立项名单.csv) | CSV |
| [`01_统计公报.md`](demo_docs/01_统计公报.md) | 长篇统计公报 |
| [`08_半年报.pdf`](demo_docs/08_半年报.pdf) | 多页财报 PDF |
| [`09_立项统计表_结构化.docx`](demo_docs/09_立项统计表_结构化.docx) | Word 表格 |

扫描件样例没有放进本仓库。OCR 仍是可选项，见 `requirements-ocr.txt`。

**参赛案例**在 [`参赛材料/`](参赛材料)：[`04_案例分析报告.html`](参赛材料/04_案例分析报告.html)、[`05_案例正文.md`](参赛材料/05_案例正文.md)，清洗后的公开名单在 [`数据集/`](参赛材料/数据集)。

---

## 一、报告里有什么

1. **「这份文档说了什么」** —— 关键要素卡片（标签 + 值 + 原文证据）。合同看期限和金额、通知看发行规模和日期、新闻看事件要素。**模板类文档的填空位会标「待填写」，不会假装它是实际内容。**
2. **自动发现的图表** —— 不是固定模板，是从文档内容反推的：财报出「各项目的本报告期排行」，统计公报出「各地区的支出排名」。
3. **读不懂会明说** —— 抽不到事实时，报告顶部红框告警并给出三条建议，而不是用几张「文本统计图」假装分析过了。

---

## 二、快速开始

**Windows 用户：双击 `启动.bat` 就行。** 首次会自动建环境、装依赖（约 3–5 分钟），之后每次秒开。详细说明见 [安装说明.md](安装说明.md)。macOS 用 [启动.command](启动.command)，见 [安装说明-macOS.md](安装说明-macOS.md)。

手动启动：

```bash
python -m venv .venv
pip install -r requirements.txt          # 必需
pip install -r requirements-ocr.txt      # 可选：扫描件 OCR（约 80MB）

python app.py                      # 默认 http://127.0.0.1:8770
python app.py --port 9000          # 换端口

python cli.py report 文档.pdf -o 报告.html     # 命令行直接出报告
python cli.py json 文档.docx -o 分析结果.json
```

浏览器打开服务地址 → 拖拽文件 → 自动分析 → 打开报告。报告同时落盘在 `outputs/`（已加入 `.gitignore`，不会进版本库）。

**耗时参考**：1.5 千字文档约 3–6 秒；186 页财报 PDF 约 3.5 分钟（含 16 次表格结构解析、205 次事实抽取）；扫描件每页 2–5 秒（默认只 OCR 前 30 页）。

**成本参考**（项目内实测记录，非估算）：855 字文档 6 次调用、6,745 token、**约 ¥0.0075**；1.5 千字约 ¥0.01–0.02；**186 页财报 205 次调用、30.2 万 token、约 ¥0.39**。**报告顶部会显示本次实际消耗的 token 与金额**，不用猜。

**模型读到了多少正文，报告里也会写明。** 抽取有字符预算（`llm.extract_max_chars`，默认 10 万字），而且是**从头截断、不是抽样** —— 超预算时报告顶部会明确标出「末尾 N 字（X%）没有送模型」，不会让人以为整份都被模型读过。不配 API Key 则零成本（纯规则模式）。单价在本地 `config.json` 的 `llm.price_in` / `price_out` 里改。

---

## 三、支持格式与解析策略

| 格式 | 解析方案 | 说明 |
| --- | --- | --- |
| PDF | PyMuPDF 为主，pypdf 回退 | 提取文本块与字号，按字号识别标题层级；自动剔除重复的页眉页脚；加密文件、损坏文件、无文本层的扫描件分别给出明确提示 |
| DOCX | python-docx | 按 XML 真实顺序遍历段落与表格，读 `Heading 1/2` 样式推断章节 |
| **XLSX** | openpyxl | 一张工作表 → 一张表格。**多行表头合并为一层列名**（`本报告期 / 营业收入`）、合并单元格向下填充、百分比还原成 15%、`单位：万元` 继承到数值列名、空行分隔的多张表分别建表。**正文不参与文本统计**——词频/句长/情感在表格行上算出来是同义反复 |
| **CSV / TSV** | 内置解析器 | 自动识别编码（UTF-8 / **GBK** / Big5）与分隔符（逗号 / 分号 / 制表符 / 竖线），支持 Excel 写的 `sep=;` 提示行。**编码错了不会报错，只会让列名变成乱码**，所以 GBK 会留一条提示 |
| Markdown | 内置解析器 | 剥离标题、列表、引用、链接、图片、代码块，保留层级与表格内容 |

**失败提示是明确的中文原因 + 处理建议**，不是一句「解析失败」：

- 加密 PDF → 「请上传无打开密码的版本」
- 扫描件（无文本层）→ 「建议先做 OCR 再上传」
- .doc（旧版）→ 「请先用 Word 另存为 .docx」
- .xls（旧版）→ 「请用 Excel / WPS 另存为 .xlsx」
- Excel 只有公式没有结果 → 「用 Excel 打开、保存一次后再上传」
- 文件类型不符 → 按文件头（魔数）识别真实格式，不盲信扩展名

---

## 四、图表生成逻辑（结论驱动）

**输入只需要一份文档，不需要预先提供任何结构化数据表。** 系统先把正文还原成「记录集」（列＝维度，行＝记录），再在记录集上试跑分析视角，只把显著性达标的结论画成图，并由结论意图 × 数据形态 × 类别基数反推图表类型。

### 推导链条

| 阶段 | 做什么 |
| --- | --- |
| ① 内容解析 | 魔数判格式 → 抽正文（PDF 取文本块与字号并保留表格结构、DOCX 按 XML 顺序取段落与表格、MD 剥语法）→ 还原章节层级 |
| ② 事实层 | **四条通道**产出统一记录集：**显式表格**（Word/MD 真表格、PDF 框线表格，PyMuPDF `find_tables`，无框线退回文本对齐策略）、**竖线对齐文本重建**（PDF 丢掉框线后按 `\|` 还原表）、**叙述句三元组**（主体 + 指标 + 数值）、**文本原生记录集**（全文无表格时的兜底：把每个句子当记录、把语言标注当维度，见 ②′） |
| ②′ 纯文本通道 | 当文档通篇是散装叙述文字时，用 text-as-data 思路重建三张宽表：**句子画像**（章节/论述功能/情感/情感分/主导主题/是否数据句/信息密度/阅读进度）、**实体提及**（实体/类型/情感/章节/进度，只出现 1 次的实体滤除）、**事件时间线**（时期/主体/事件类别/章节）。实测同一份纯叙述文档：记录数 12 → 41+，自动结论 3 → 10 |
| ③ 维度画像 | 逐列判定数据形态：类别 / 数值 / 时间 / 有序 / 标识。`序号` 判为标识列不参与求和，`年份` 判为时间列，`进度`类分桶判为有序列（只当轴不作构成），唯一值占比 >60% 的列（项目名称）不作维度。**数值判定是严格的**：只认纯数字与百分比，`0-10%` 这类分桶标签不会被误当成数值 |
| ④ 度量列选择 | 按列名语义挑（情感/信息密度 → 经费/金额/数量…），否则取最右侧数值列；**所有数值限定同一量纲**，绝不混合「项」与「万元」 |
| ⑤ 结论层 | 七种视角逐个试跑并打显著性分，不达标直接丢弃：构成 / 排名 / 趋势 / 交叉 / 分布 / 集中度 / 共现 |
| ⑥ 去重择优 | 同维度只出一种图；类别 ≤8 优先环形（读占比），>8 优先横条（读次序）；弱候选出局；交叉图全篇最多 2 张。**函数依赖的两列不做交叉**（如「情感 × 情感分」「实体 × 实体类型」—— 知道一个就必然知道另一个，卡方再大也只是同义反复） |
| ⑦ 表达层 | 输出「画什么」的规格（类型 / 类目 / 序列 / 单位），前端按类型分派渲染器；新增类型无需改模板 |

### 七种视角与选型规则

| 视角 | 触发条件 | 图表 |
| --- | --- | --- |
| 构成 composition | 类别 3–14 且不均衡度足够 | 环形图 donut |
| 排名 ranking | 类别 ≥4，首末倍数 ≥2 | 横向条形 bar-h |
| 趋势 trend | 时间维度 ≥3 个时点 | 折线（带面积） |
| 交叉 cross | 两类别维度列联，卡方归一化达标 | 热力图 heatmap |
| 分布 distribution | 数值样本 ≥15 | 直方图 histogram |
| 集中度 pareto | 类别 5–15，≤45% 类别贡献一半 | 帕累托 pareto |
| 对比 contrast | 组均值差异 ≥1.8 倍且每组 ≥2 样本 | 纵向条形 bar-v |
| 共现 cooccurrence | 共现词对 ≥8（已剔除切词伪影） | 关系图 graph |

每张图在报告中附带：自动生成的结论句、显著性分数、「为什么用这张图」、统计口径、可展开的支撑数据表。

### 语言形态计量（辅助部分）

| 模块 | 方法 |
| --- | --- |
| 基础统计 | 字数 / 段落 / 句子 / 章节、平均句长、词汇量、TTR、阅读时长 |
| 关键词 | TF-IDF + TextRank + 词频，归一化后 0.45/0.35/0.20 融合 |
| 词云 | 词频 Top 120，自绘 canvas 螺旋布局（不依赖 echarts-wordcloud 插件） |
| 关键短语 | 2–4gram + PMI 凝固度 + 左右邻字熵过滤 |
| 主题分布 | 词共现矩阵 + 贪心聚类 |
| 句长与可读性 | 分桶直方图、章节走势、0–100 可读性指数 |
| 关键实体 | 词性 `nr/nt/ns/t` + 正则 + 姓氏表与称谓上下文校验 |
| 时间线 | 带时间标记的句子归一化排序 |
| 情感与语气 | 内置词典 + 否定翻转 + 程度副词加权 → 篇章/章节/走势三层 |
| 大模型摘要（可选） | OpenAI 兼容接口，未配置时静默降级 |

---

## 五、报告内容

**A 区 · 自动发现的分析视角**：还原出的记录集卡片 + N 个结论模块（数量与种类由文档决定，0–10 张）。

**B 区 · 语言形态测量**：概览指标卡 → 01 章节结构 → 02 高频关键词 → 03 词云 → 04 关键短语 → 05 主题分布 → 06 句长与可读性 → 07 关键实体 → 08 事件时间线 → 09 情感与语气 → 10 代表性原句。

报告能力：

- **统一设计系统**：纸墨底色 + 宋体标题 + 编号模块 + 细线留白，深浅两套配色
- **响应式**：宽屏多列，窄屏单列
- **导出**：打印 / 存为 PDF、**导出全部图表矢量 SVG**（含自动发现的图）、**导出数据表 CSV**（含结论句、显著性、口径与支撑数据）、导出 PNG、导出 JSON、下载 HTML
- **降级可见**：任何模块失败只在报告中标记该模块，其余照常输出

---

## 六、配置

仓库只提交 `config.example.json`。`启动.bat` / `启动.command` 在缺少 `config.json` 时会从模板复制一份。密钥只写在本地的 `config.json` 里，该文件已被 `.gitignore` 排除。

编辑本地 `config.json`（或启动时 `--config 路径`）：

```json
{
  "port": 8770,
  "max_upload_mb": 50,
  "max_pages": 2000,
  "max_chars": 2000000,
  "inline_assets": true,
  "llm": { "enabled": false, "base_url": "", "api_key": "", "model": "" }
}
```

大模型增强项也可用环境变量（优先级高于配置文件）：

```bash
DOCVIZ_LLM_ENABLED=1
DOCVIZ_LLM_BASE_URL=https://api.example.com/v1
DOCVIZ_LLM_API_KEY=sk-xxx
DOCVIZ_LLM_MODEL=deepseek-chat
```

任何一项未配置，摘要自动回退为规则生成的版本。接口是 OpenAI 兼容的，示例里的模型名是 DeepSeek，换成其他兼容服务即可。

---

## 七、项目结构

```
app.py / cli.py                    服务入口 / 命令行入口
config.example.json                配置模板（无密钥）
demo_docs/                         可直接分析的样例文档
现场演示/                          预生成 HTML 报告、演示讲稿、现场用 PDF
参赛材料/                          案例比赛正文与清洗后的公开名单
docs/                              架构说明、评测记录、设计复盘
site/index.html                    说明站点（推导链、方法边界）
docviz/
├── config.py                      限额、路径、LLM 配置
├── models.py                      DocumentModel（统一文档模型）
├── pipeline.py                    分析编排（模块失败自动降级）
├── nlp/                           分句、分词、词性、停用词
├── extractors/                    base / pdf / docx / xlsx / csv / tabular / md / factory / ocr
├── planner/                       图表规划层
│   ├── records.py                 事实层：表格/竖线/清单/三元组四通道 + 列的维度画像
│   ├── textrecords.py             通道 D：纯文本原生记录集（句子画像/实体提及/事件时间线）
│   ├── findings.py                结论层：分析视角 + 显著性打分 + 函数依赖检测 + 去重择优
│   ├── chartspec.py               表达层：图表选型规则与降级为文本表
│   └── roster_charts.py           名单型文档的图表
├── analyzers/                     stats keywords phrases entities sentiment
│                                  readability topics timeline llm_* insights
│                                  roster_profile / roster_insight / roster_business
├── report/                        builder + 模板 + report.js + 本地图表库
├── web/                           上传页与 HTTP 接口
└── data/                          停用词、情感词典、姓氏表、高校省份表
tests/                             提取与图表自检脚本（python tests/test_*.py）
tests/eval/                        评测脚本与书面结果（大型语料目录未入库）
tools/                             跨年对比、文档合并等辅助脚本
outputs/                           报告落盘目录（不入库）
```

---

## 八、性能与稳定性

- 上传分块写入磁盘（1MB/块），边写边校验大小上限，不整篇驻留内存
- PDF 逐页解析，超过 `max_pages` / `max_chars` 截断并在报告顶部标注
- 分析在线程池执行，不阻塞服务
- 词表上限 `max_vocab`、共现窗口固定，避免 O(n²)；词性统计与实体抽取按采样上限截断
- 临时文件处理完即删

参考：50 页 PDF / 3 万字文档，端到端约 1–3 秒（不含大模型调用）。

---

## 九、后续可扩展

- 批量上传与多文档横向对比（架构已按单文档管线分层，加一层对比聚合即可）
- OCR 兜底（扫描件接 PaddleOCR / OCRmyPDF；本仓库未附扫描件样例）
- 导出 Word / PPT 版报告
- 自定义停用词与领域词典（`docviz/data/userdict.txt`）

---

## 十、依赖

`fastapi` `uvicorn` `python-multipart` `jinja2` `pymupdf` `pypdf` `python-docx` `openpyxl` `jieba` `httpx`

图表库：`ECharts 5.5`（已下载到 `docviz/report/static/vendor`，内联进报告，离线可用）。

词云**不使用** `echarts-wordcloud` 插件，而是 `report.js` 里自绘的 canvas 螺旋布局（同步渲染、无插件依赖）。原因：该插件在部分页面环境下会静默不渲染——不报错、无异常，就是不出图，且只在内联进完整报告时才复现，难以定位。

---

## 十一、报告渲染自检

报告「结构完整但图表全空」是一类隐蔽故障，已加三道拦截：

1. **构建期语法自检**：`builder.py` 用 `node --check` 校验内联脚本，语法错误直接中止生成并报错
2. **注入兜底**：渲染后检查 HTML 中必须存在 `renderAll()`，防止模板变量未注入（例如旧进程配新模板时，Jinja2 会把 `{{ render_js }}` 静默渲染成空串）
3. **渲染验收脚本**：`tests/verify_report.py` 用无头 Chrome 读每张 canvas 的实际像素，报告「画出来了没有」是可验证的，不靠肉眼

```bash
python tests/verify_report.py outputs/xxx.html      # 需要 pip install websocket-client
# 输出：sample-分析报告-20261022-170151.html: 12/12 张图表已绘制
```

渲染脚本 `docviz/report/static/report.js` 是独立静态文件，不经 Jinja2 渲染，避免模板引擎改动 JS 里的括号。

自检脚本示例：

```bash
python tests/test_csv.py
python tests/test_xlsx.py
python tests/test_tables.py
python tests/test_persons.py
```
