# DOCVIZ · 完整项目交接说明

> **面向**：接手的同事，以及替同事读这个包的 AI Agent
> **打包日期**：2026-11-05　|　**版本状态**：v0.16（2026-10-27）
> **源项目**：本地文档可视化分析工具（PDF / Word / Excel / CSV / Markdown → 中文单文件 HTML 报告）
>
> **本文件随压缩包提供。仅凭本包即可完成环境重建、运行、测试与继续开发，不需要向原作者索要任何额外材料。**
>
> ⚠️ **本包 `config.json` 内含原作者的真实 LLM API 密钥。使用与保管要求见第 6 节，动手前先读。**

---

## 0. 先读这一页（30 秒版本）

1. **这是什么**：本地跑的文档分析工具。上传一份文档，产出一份可离线打开、可直接分享的单文件 HTML 报告，里面有关键要素卡片、自动发现的统计图表、以及每条数字的原文证据。
2. **怎么跑**：`pip install -r requirements.txt` → `python app.py` → 浏览器打开 `http://127.0.0.1:8770` → 拖文件进去。Windows 也可直接双击 `启动.bat`。
3. **怎么验**：`python tests/eval/final_acceptance.py`（7 份文档完整验收），以及 `tests/` 下各 `test_*.py` 自检脚本（命令表见第 5 节）。
4. **能不能不配密钥跑**：能。自动退回纯规则模式，能力下降但不出错、不花钱。
5. **本包密钥状态**：已填好，且 `extract_resolve = true`，**开箱即走 LLM 主导抽取**。详见 6.2 的一个反直觉细节。
6. **改代码前**：先读第 3 节「铁律」。这个项目的事故几乎都不是"功能没写"，而是"尺子先坏"和"错位比缺失更糟"。

---

## 1. 目录地图

包内顶层目录 `docviz-handoff-20261105/` **就是项目根目录**，内部目录结构与源项目完全一致，未做重组、未裁剪文件、未改写源文件。

| 路径 | 内容 | 接手时能否删 |
|---|---|---|
| `docviz/` | **核心代码**（72 文件）。`planner/` 三层、`nlp/`、`extract/`、`web/`、`render/` 等 | 不可删 |
| `app.py` | Web 服务入口（FastAPI + uvicorn，默认 8770） | 不可删 |
| `cli.py` | 命令行入口（`report` / `json` 两个子命令） | 不可删 |
| `docviz/config.py` | 全局配置、LLM 开关与 `ready` 判定，**理解密钥机制必读** | 不可删 |
| `config.json` | 本地运行配置，**含真实 API 密钥** | 可替换为自己的，但不可提交到仓库 |
| `config.example.json` | 脱敏配置模板（密钥字段留空） | 保留 |
| `requirements.txt` / `requirements-ocr.txt` | 必需 / 可选（OCR）依赖 | 不可删 |
| `tests/` | **全部测试脚本 + 评估语料 + gold 标注**（271 文件，含 33 个 PDF） | 不可删 |
| `tests/eval/` | 抽取评估、留出集、A/B 诊断、最终验收脚本 | 不可删 |
| `tests/fixtures/` | 结构化夹具 | 不可删 |
| `demo_docs/` | 8 种形态的样例输入（名单 / 条款 / 叙事 / Excel / CSV / 扫描件 / 财报 / 统计公报） | 保留，是自测入口 |
| `outputs/` | 363 个预生成 HTML 报告（**产物，非源码**，约 376 MB） | **可整体删除**，跑一次会重新生成 |
| `演示报告/` | 30 个演示用 HTML 报告（产物） | 可删 |
| `现场演示/` | 2 个真实 PDF、话术 / 逐字稿 / 一页纸、预生成对比报告 | 可删 |
| `现场测试/` | 5 篇人民网短文（纯叙述，适合快速自测）+ `manifest.json` | 可删 |
| `docs/` | 架构与决策文档（12 篇，含 `LLM_FIRST_ARCHITECTURE.md`、`WHY_IT_KEEPS_BREAKING.md`、`项目介绍.md` 等） | 建议保留 |
| `.workbuddy-ai/memory/` | 原项目逐日决策日记 + 压缩后的长期笔记，**第 3 节铁律主要出自这里** | 建议保留 |
| `data/` | 空目录（预留） | 保留占位 |
| `tools/` / `site/` | 辅助脚本与静态页 | 保留 |
| `README.md` / `安装说明.md` / `使用说明.md` / `RELEASE_CHECKLIST.md` / `到地方怎么打开.md` / `启动.bat` / `安装OCR.bat` | 面向人看的文档与一键启动脚本 | 建议保留 |
| `HANDOFF.md` / `MANIFEST.csv` / `PACKAGE_FILES.sha256` | **本次打包新增**：本说明、目录清单、全包逐文件校验值 | 保留 |

`MANIFEST.csv` 是上表的机器可读版本，含逐目录文件数、体积与可删性；`PACKAGE_FILES.sha256` 可用于验证解压后文件未被改动。

**未纳入本包**：`参赛材料/`（与本项目无关的比赛材料，含个人签名文件）、`__pycache__/`、`*.pyc`、`.vscode/`、`.llm_extract_cache.json` 等可再生缓存。

---

## 2. 核心逻辑

### 2.1 一句话架构

> **结构先验本地（便宜且确定）→ 抽什么交给 LLM（开放域）→ 数值可信本地校验 → 统计与图表本地。**
> 模型只说"看什么"，**永远不说"画什么"**。图表选型走本地闸门。

这是全项目最核心的一条纪律。解法写在 prompt 和上下文里，不写在 `if-else` 里——因为规则永远追不上无限体裁（已证伪过"一个体裁一段规则"，会退化成已知体裁白名单）。

### 2.2 图表三层（`docviz/planner/`）

| 层 | 文件 | 职责 |
|---|---|---|
| 事实层 | `records.py` | 记录集 + 列画像，回答"手里有什么数据" |
| 结论层 | `findings.py` | 视角 + 显著性 + 去重择优，回答"哪些值得说" |
| 表达层 | `chartspec.py` | 选型规则，**只说画什么**，不产生事实 |

**图表是结论的图形化，不是模板的填充。** 不达标就不出图（显著性低、样本不足、分布过均匀一律丢弃），报告里不留凑数图。同一份文档两次出图种类可以完全不同。

### 2.3 事实四条通道

- ①②③ 依赖原文已有结构：**显式表格** / **竖线对齐文本** / **清单与叙述句三元组**。
- ④ `textrecords.py` 的 **text-as-data**：无表格时把每句当一条记录、每个 NLP 标注当一个维度列，重建「句子画像 / 实体提及 / 事件时间线」。纯叙述样本实测记录 12 → 41+、结论 3 → 10。

### 2.4 九类伪图表闸门（通用规则，均在 `findings.py`）

函数依赖列不交叉 / 共享值域列不交叉 / 数值判定必须严格（`looks_numeric` 不认 `0-10%`）/ 度量型用均值不用求和 / 单值维度不出图 / 小样本不撑构成图 / **名册不是时间序列**（`_timeline_premise`）/ 系统自切等分桶不能当观测轴（计数挡、均值放行）/ 值域退化不出图。

闸门必须配对照组，只会喊"不行"的闸门等于没有闸门（`tests/test_timeline_gate.py` 有 10 个用例）。`信息密度随进度`（倒 U）**予以保留**——判据不是"轴是不是系统切的"，而是结论是否同义反复。

### 2.5 证据分级 T1–T5

判据不是"有没有数字"，而是"这个数能不能被人用同一套规则重算出来"：

| 级别 | 含义 | 允许的统计 |
|---|---|---|
| T1 | 字面数值 | 任何统计 |
| T2 | 可计数 | 频次 |
| T3 | 序数编码 | **只比方向强弱，不可作差求和** |
| T4 | 模糊量词 | 只看区间重叠 |
| T5 | 无依据 | **禁止** |

T3 由 `text-stance` 通道 + `diverging` 视角落地，带 `derived=True` 徽章、显著性 ×0.85。

### 2.6 方法定位（对外表述要准确）

- **A 事实层 + 结论层 = 真数据分析**：分组聚合、交叉列联、卡方、变异系数，口径可复核。
- **B 语言形态层 = 文本计量**：词频 / 句长 / TTR / 情感 → 只能写「描述性统计」，**不要写「数据分析表明」**。
- 整体**不是推断性统计**：无抽样设计、无 p 值假设检验，结论只对这一份文档成立，不可外推。

---

## 3. 项目铁律（每条都是真实事故换来的，改代码前先读）

1. **尺子先坏 —— 顺序永远是先查尺子再改系统。** 已发生 8+ 次「总分掉了但错的不在系统」：容差写成 `max(0.5, |b|*0.01)`、每个 gold 各自扫行取首匹配无一对一分配、两套 gold 符号约定矛盾、`_literal_values` 另写一份旧正则、`_table_pairs` 取错列、`collect_errors` 没跟着加表格摊平、`prf()` 在 `npred=0` 时返回 0.0（哑火 ≠ 全是幻觉，应记 `None`）、诊断脚本漏关 LLM 开关、测试脚本读 `m.meta["warnings"]` 而警告实际在 `m.warnings`。
   **规律：同一个口径写了两份，一定会漂移。改了抽取口径，必须同步检查评估口径。** 工具：`tests/eval/audit_sign.py`、`ab_direction.py`、`diag_subject.py`。
2. **错位比缺失更糟。** 错位的表格 / 列名，图照样画得出来，只是每个数挂错名字，用户看不出来。竖排表格列数拼不齐就**整表放弃**；分节标题必须丢弃，否则标题抢走下一行的数，后面每行都错一格。PDF 表头"从上一页找"已验证失败并回退——比没有列名更糟。扫描件 OCR 数字被切碎时宁可不给表，但要用 `weak_pages` 告诉用户。
3. **词表纪律。** 凡写词表先问"这条是语言通用的，还是只在当前样例里成立？"通用单位表在 `docviz/nlp/units.py`，是**全局耦合点**（改一处波及所有体裁）。方向动词是语言学封闭类，加它不违背纪律；真正领域差异在"什么算单位"。**单字剥离集（`_PREAMBLE`）原理上不成立**——它假设虚词字和名词首字不重叠（地→方、年→龄、月→活、所有者权益、会/应/需/能/可，6 次事故同一个设计缺陷）。专名不能靠词表。
4. **指标全绿 ≠ 产品干净。** 两次实证：orgs 修好 5 条吞词误报，分数一分没涨；persons 在 4 份 gold 上 1.00，但打印全语料发现另外 8 份全是假人名（柳树 / 沙滩 / 严格执行 / 高峰）。**每次改实体规则，必须把全语料输出打印出来人眼看一遍。**
5. **实现层要点**：表格用 `find_tables` 认行列、`get_text("words")` 填内容；合并单元格的 `rect` 是 `None`，不判空会 TypeError 导致整份 PDF 提取失败；归属判断用**词的中心点**（四角包含会让边界词重复落格）；**空单元格必须保留**（曾因过滤空格导致整表左移一格，42 行记录全在、13 张图全画、忠实性 1.00，唯一表现是主体得分 0.00）；表头判据是"整行全数值才算数据行"；单位列是量纲名不是单位本身。
6. **配置与 prompt**：缓存键必须含**模型名 + prompt 版本**，否则换模型 / 改 prompt 静默命中旧答案；prompt 规则会互相干扰，**一次只加一条、必须 A/B、失败立刻回退**；**守卫不能写成准入条件**（`if A and B:` 不满足时会落到 `return True` 放行，代码里看不出来）；垃圾主体会挡住兜底逻辑；LLM 归位三态要把"答未指明"和"没作答"分开；弃权要加 `_looks_fragment` 闸门；证据范围里数值 / 单位必须落在**本段**，subject 允许落在"上文 + 本段"。
7. **留出集纪律**：抓完不分析 → 先标 gold（读原文、不看系统输出）→ 再改代码 → 最后跑评估。**顺序反了就退化成"照着系统输出编答案"。** 任何指标必须给新旧两套语料的两个数字。

---

## 4. 运行方式

### 4.1 环境

- Python **3.13**（源环境 3.13.14）；FastAPI + uvicorn。
- 建议建独立虚拟环境，不要装进系统 Python。
- 产物默认落 `outputs/`（由 `docviz/config.py` 的 `BASE_DIR / "outputs"` 决定）。

### 4.2 安装

```bash
python -m venv .venv
.venv/Scripts/activate          # Windows；Linux/macOS 用 source .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-ocr.txt   # 可选：扫描件 OCR，约 80 MB
```

依赖坑（都是实测）：

- `pymupdf` **必须 `<2`**（已在 requirements.txt 锁死）。2.0 会连带装 `pymupdf4llm` / `onnxruntime` 等一大串，首次安装实测 16 分钟；本项目只用 `find_tables` / `get_text("words")` / `bbox` 这几个稳定 API，1.x 完全够用。
- OCR 需要 **opencv 完整版且 ≥4.10**：headless 包缺 `cv2.gapi`，4.9 与 numpy 2.x 不兼容；卸载残留的 `~pencv*` 目录要手删。
- pip 装不动就换阿里云镜像（清华源没有 rapidocr）。

Windows 用户可直接双击 `启动.bat`（首次自动建环境装依赖，约 3–5 分钟）。

### 4.3 启动

```bash
python app.py                       # 默认 http://127.0.0.1:8770
python app.py --port 9000           # 换端口
python app.py --config 别的配置.json  # 换配置文件
```

浏览器打开服务地址 → 拖拽文件 → 自动分析 → 打开报告，报告同时落盘在 `outputs/`。

### 4.4 命令行出报告

```bash
python cli.py report 文档.pdf -o 报告.html
python cli.py json 文档.docx -o 分析结果.json
```

**耗时参考**：1.5 千字约 3–6 秒；186 页财报约 3.5 分钟；扫描件每页 2–5 秒（默认只 OCR 前 30 页）。
**成本参考**（实测）：855 字约 ¥0.0075；1.5 千字约 ¥0.01–0.02；186 页财报 205 次调用 / 30.2 万 token / 约 ¥0.39。报告顶部会显示本次实际 token 与金额。不配密钥则零成本。

### 4.5 Windows / 沙箱环境坑

- 长驻服务要用后台方式启动（前台 `&` 会被回收）。
- `curl` 访问 localhost 要加 `--noproxy '*'`。
- **改完模板 / builder 必须重启 8770**，否则旧进程把新变量渲染成空串。
- **禁止用"HTML 里是否含关键字"判定图表渲染成功**（曾把 12 张全空的报告当验收通过），要用 `tests/verify_report.py`（无头 Chrome 读 canvas）。
- 中文期刊 / 裁判文书网是 JS 渲染，`curl` 抓不到正文，要用能执行 JS 的抓取方式。

---

## 5. 测试方式

所有命令在**项目根目录**执行。

| 命令 | 用途 |
|---|---|
| `python tests/eval/eval.py` | 抽取评估主脚本（改规则前后各跑一次） |
| `python tests/eval/final_acceptance.py` | **完整验收**：7 份文档（叙事 4 / 条款 1 / 结构化 1 / 扫描件 1） |
| `python tests/test_tables.py` | 表格结构自检（6 夹具，带对照组） |
| `python tests/test_timeline_gate.py` | 伪图表闸门（10 用例） |
| `python tests/test_subject.py` / `test_cnnum.py` / `test_orgs.py` / `test_persons.py` / `test_places.py` | 主体、中文数字、机构、人名、地名规则自检 |
| `python tests/test_xlsx.py` / `test_csv.py` / `test_rotated_pdf.py` / `test_composition_topn.py` / `test_extract_errors.py` | 各格式与边界自检 |
| `python tests/verify_report.py outputs/xxx.html` | 图表渲染验收（无头 Chrome 读 canvas） |
| `python tests/eval/audit_sign.py` / `ab_direction.py` / `diag_subject.py` | 指标异常时**先查尺子**的诊断工具 |
| `python tests/eval/compare_unseen.py` | 留出集对比 |

**验收基线（v0.16）**：开发集召回 1.00 / 主体 0.96；留出集 1.00 / 0.93；**忠实性 1.00（始终没编过数）**。纯规则模式：开发集 0.91 / 0.90，留出集 0.83。八套夹具 + `final_acceptance.py` 是回归底线。

**改任何抽取规则的正确姿势**：先跑一次 `eval.py` 存基线 → 改代码 → 再跑一次给新旧两套语料两个数字 → 指标掉了先按第 3 节第 1 条查评估口径，别急着改系统。

---

## 6. API 密钥：包含方式与使用要求

### 6.1 密钥在哪里

| 项 | 值 / 位置 |
|---|---|
| 配置文件 | 项目根 **`config.json`** |
| 密钥字段 | `llm.api_key`（**本包已填真实值**，35 字符） |
| 服务地址 | `llm.base_url` = `https://api.deepseek.com` |
| 模型 | `llm.model` = `deepseek-chat` |
| 脱敏模板 | `config.example.json`（密钥 / base_url / model 三字段留空） |
| 代码读取点 | `docviz/config.py` → `Config.load()`：无参数时自动读项目根 `config.json`；`app.py --config <路径>` 可指定别的配置 |
| 环境变量兜底 | `LLMConfig.from_env()` 支持 `DOCVIZ_LLM_API_KEY`、`DOCVIZ_LLM_BASE_URL`、`DOCVIZ_LLM_MODEL`、`DOCVIZ_LLM_ENABLED`、`DOCVIZ_LLM_EXTRACT` 等。**注意：`config.json` 存在时其字段会覆盖环境变量**，想用环境变量注入需先移走 / 改名 `config.json` |

**换成自己的密钥**：把 `config.example.json` 复制为 `config.json`，填 `llm.base_url` / `llm.api_key` / `llm.model` 三项，其余保持默认即可。

### 6.2 反直觉但必须知道：当前 `llm.enabled = false`，但 LLM 抽取是开着的

`docviz/config.py` 里各通道的 `ready` 判定**相互独立**：

- `ready = enabled and base_url and api_key and model` —— 只管「摘要类增强」，当前 `enabled: false` → 关。
- `extract_ready = extract_resolve and base_url and api_key and model` —— **不检查 `enabled`**。当前 `extract_resolve: true` → **开**。
- 同理 `table_ready` / `profile_ready` 也不检查 `enabled`，且 `table_resolve` / `profile_resolve` 未在 config.json 中显式设置，走代码默认 `true` → 开。

也就是说：**本包拿到就能跑 LLM 主导的事实抽取、表格结构解析和文档画像，不需要改 `enabled`。** 此外当前 `extract_only_empty: false`，表示「全量送检、模型是主抽取器而非补漏器」（这是提高 LLM 比重的开关，成本也更高）。若只想让模型补漏，把它改回 `true`。

`subject_resolve` / `subject_auto` 当前为 `false`（论元归位走规则）。若要做主体归位的 A/B，再单独打开。

### 6.3 使用要求（务必遵守）

1. **仅限本项目内部开发与测试使用**，不得挪作他用、不得用于对外提供的服务。
2. **禁止二次转发本包**、禁止把包内 `config.json` 单独发给第三方、禁止把包上传到公开网盘或代码托管平台。
3. **禁止提交到任何 Git 仓库**。项目 `.gitignore` 已明确排除 `config.json`（注释写着「含 API 密钥，绝不能提交」），**不要删掉这条规则、不要 `git add -f`**。要提交配置改动时改 `config.example.json`。
4. **额度共用、费用记在原作者账户**。并发 `llm.extract_concurrency = 4`、单文档字符预算 `llm.extract_max_chars = 100000`、批大小 `llm.extract_batch = 8`、超时 180 秒。跑大批量语料（尤其 `tests/eval/` 全量重跑、186 页财报、统计公报 12.6 万字）前先估算调用量，必要时调小预算或临时关掉 `extract_resolve`。
5. 报告顶部会显示本次消耗的 token 与金额（单价 `llm.price_in` / `price_out`，默认 1.0 / 2.0 元每百万 token），请以实际显示为准，不要按固定值猜成本。
6. **一旦怀疑外泄、或同事离开项目，立即通知原作者轮换密钥。** 该密钥与账户绑定，无法从调用方区分使用者。
7. 长期协作建议各自申请自己的密钥并用 `config.example.json` 建本地 `config.json`，避免额度纠缠。
8. **不配密钥也能用**：`base_url` / `api_key` / `model` 任一为空时各 `ready` 均为 false，自动退回纯规则模式，不报错、不花钱，但召回与主体准确率明显下降（见第 5 节纯规则基线），扫描件也不会有表格还原。

---

## 7. 已知边界（原因已查清，不要重复试）

1. **PDF 表头 21 张退化**：表头在上一页，模型看不到本页之外的字；几何方式"从上一页找表头"已验证失败（会把数据行当表头，比没有列名更糟），已回退。剩余属于"表头根本不存在"（键值对表 / 纯数据表）。
2. **扫描件 OCR 质量差的页**：数字被切碎无法修复，已用 `weak_pages` 主动提示哪页没读好，设计上宁可不给表。
3. **纯规则模式下扫描件无表格**：`table_ready = false`，设计如此，不是 bug。
4. **学术论文样本一篇没拿到**（全文要登录），不能声称"论文体裁已验证"。
5. **PDF 财报的机构抽取整体不可信**（jieba 对短片段一律标 `n`），建议人工核对。
6. **多文档对比**：架构保留升级位，但本期未实现。
7. **`llm.extract_max_chars` 是"从头截断"不是抽样**：超预算时尾部整段模型没看过，报告顶部会明确写出"末尾 N 字（X%）没有送模型"，不要默认全文都被读过。

---

## 8. 现有文档索引（按问题找文档，不必通读）

| 想回答的问题 | 去看 |
|---|---|
| 这工具能干什么、支持哪些格式、大概多少钱 | `README.md` |
| 怎么在本机装起来 / 装不上怎么办 | `安装说明.md`、`启动.bat`、`安装OCR.bat` |
| 界面怎么点、报告怎么看 | `使用说明.md`、`到地方怎么打开.md` |
| 现场演示按顺序怎么讲、每份样例的看点 | `demo_docs/演示清单.md`、`现场演示/演示操作清单.md` |
| 为什么架构改成 LLM 主导 | `docs/LLM_FIRST_ARCHITECTURE.md`、`docs/upgrade_roadmap.md` |
| 历史上反复出问题的原因 | `docs/WHY_IT_KEEPS_BREAKING.md`、`.workbuddy-ai/memory/MEMORY.md` |
| 某次改动的具体过程与决策 | `.workbuddy-ai/memory/2026-10-*.md` 逐日日记 |
| 发布前要检查什么 | `RELEASE_CHECKLIST.md` |
| 汇报 / 对外介绍口径 | `docs/项目介绍.md`、`docs/汇报提纲-20261029.md` |
| 数据接入与分方向测试结论 | `docs/教育部数据接入报告.md`、`docs/分方向能力测试报告.md` |

---

## 9. 接手后建议的第一步

1. 按第 4 节建环境，跑 `python tests/eval/final_acceptance.py`，确认能复现第 5 节基线。
2. 打开 `http://127.0.0.1:8770`，拖 `demo_docs/02_高校立项名单.md`（名单型，3.5 秒）和 `demo_docs/03_劳动合同.md`（条款式，3.4 秒），直观感受"同一套系统输出形态完全不同"。
3. 读第 3 节铁律 + `.workbuddy-ai/memory/MEMORY.md`，再动代码。
4. 改动前跑 `tests/eval/eval.py` 存基线；指标异常先用 `tests/eval/audit_sign.py` 查尺子。
5. 若要长期维护，第一件事是**把密钥换成自己的**（6.1 / 6.3 第 7 条）。

---

*本说明由打包脚本生成，内容依据源项目 README、`docs/`、`.workbuddy-ai/memory/` 与 `docviz/config.py` 源码整理。*
