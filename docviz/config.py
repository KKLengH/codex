"""全局配置：限额、路径与可选的大模型增强项。"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(__file__).resolve().parent / "data"
OUTPUT_DIR = BASE_DIR / "outputs"

# 常见中文电子书的页眉页脚噪音长度上限
# **单文档送给大模型的字符预算。**
#
# 这个值直接决定"模型能看到多少正文"，而抽取是**从头截断、不是抽样** ——
# 预算不够时，尾部整段模型一眼都看不到。实测 186 页财报：
# 待抽取 94,744 字，预算 3 万时**只有 31% 进了模型，69% 从没被看过**，
# 而那恰恰是规则抽不到、最需要模型的部分。
#
# 3 万是早期按"单份公文几千字"定的，对财报/年报这类长文档远远不够。
# 10 万字的代价约为原来 3 倍调用量（财报实测 ¥0.3 → ¥0.8 量级），
# 换来的是常见长文档**整份进入模型**。要控成本就改小，报告里会如实说明截掉了多少。
DEFAULT_EXTRACT_MAX_CHARS = 100_000

HEADER_FOOTER_MAX_LEN = 40


@dataclass
class LLMConfig:
    """可选增强项：未配置时自动跳过，不影响主流程。"""

    enabled: bool = False          # 总开关：摘要等增强项
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    timeout: float = 60.0
    max_input_chars: int = 6000
    temperature: float = 0.3
    # 论元归位：只把"这个数在说谁"这一步换成大模型，数值定位仍走规则。
    # 独立于 enabled —— 可以只开归位、不要摘要。
    subject_resolve: bool = False
    subject_batch: int = 12        # 每批几个数值槽位
    subject_max_slots: int = 240   # 单文档最多处理多少槽位（成本控制）
    subject_temperature: float = 0.0   # 归位要可复现，不要创造性
    # 按需归位：先用一次小批量请求抽样探测，比较"规则主体 vs 大模型主体"的一致率，
    # 一致率低于阈值才做全量归位。
    # 不用"规则主体缺失率"当闸门的原因：那个数会被去重压扁（统计公报去重前 54%、
    # 去重后只剩 10%），且"加值""校生"这类截断碎片会被算成"抓到了"。
    subject_auto: bool = False
    subject_auto_threshold: float = 0.6    # 抽样一致率低于这个值 → 全量归位
    subject_probe_slots: int = 24          # 抽样探测用多少个数值槽位
    # 事实抽取：让模型自己决定"句子里哪些是可计量事实"，连数值一起给。
    # 与 subject_resolve 的区别：subject_resolve 只补主体，救不了"数值压根没抽出来"
    # （`4～6℃` 因 ℃ 不在单位表、`下降1.8%` 因负值被丢、`10～18毫米` 只抽到右端）。
    # 输出全部过本地字面校验，模型编的数进不来。
    extract_resolve: bool = True
    # **出厂默认改为开启**（2026-10-26）。理由：普适性的核心是"语义判断交给模型"，
    # 而规则层的语义判断（主体、单位、方向、人名）每换一种体裁就要加一批判据，
    # 永远追不上。实测 LLM 主导把召回 0.47 → 0.89、主体 0.43 → 0.75，
    # 且忠实性仍是 1.00（本地字面校验兜住了幻觉）。
    # 没配 base_url / api_key 时 `extract_ready` 为 False，自动退回纯规则，
    # 所以离线用户不受影响。
    # 表格结构解析：把"结构可疑"的表（表头缺失、行宽不一致）交给模型重建。
    # 只对可疑表调 —— 实测 186 页 PDF 的 74 张表里约 24 张命中，
    # 其余 50 张本地解析已经够用，没必要花这笔钱。
    # **默认开**：它是"普适性"的第一块砖（表头/合并单元格/跨页续表/数字拼碎
    # 四个结构问题一次全解）。没配 base_url / api_key 时自动跳过，不影响纯规则。
    table_resolve: bool = True
    table_temperature: float = 0.0     # 结构解析要可复现
    table_max_rows: int = 60           # 单张表最多送多少行（成本闸门）
    # 文档画像：模型读完文档后回答"这是什么 / 该看什么 / 关键要素是什么"。
    # 这是**条款式文档出有意义分析的唯一路径** —— 合同/法规/政策没有表格，
    # 事实只有 4-5 条，统计图的显著性永远输给 1000+ 句的句子画像，
    # 于是图全是"论述功能构成"这类元维度。它们要的不是图，是要素清单。
    # 只调一次、只送前 3000 字，成本约 ¥0.005/份。
    profile_resolve: bool = True
    profile_temperature: float = 0.0
    extract_batch: int = 8             # 每批几句
    extract_max_chars: int = DEFAULT_EXTRACT_MAX_CHARS
    extract_temperature: float = 0.0   # 抽取要可复现
    # **计价（元 / 百万 token）**。用户最常问"这一下花了我多少钱"，
    # 而模型单价各不相同、还会随峰谷变，所以做成配置项而不是写死。
    # 默认按 DeepSeek V4 Flash 非高峰价；用别的服务改这两个数就行。
    price_in: float = 1.0
    price_out: float = 2.0
    # 只把"规则一条事实都没抽到"的句子送去抽取。
    # 理由：规则能抽到的句子，抽取通道多数只是重复抽一遍；真正的增量在
    # 规则颗粒无收的句子（纯表格竖排、`4～6℃`、`下降1.8%`）。
    # 实测 8102 字的文档全句送检要 2 分钟以上，只送空句后请求数下降一个量级。
    # **默认改为全量送检**（2026-10-26）。原来默认 True（只送规则抽空的句子），
    # 是成本优化，但它有个致命副作用：**规则抽错主体的句子，模型永远看不到**。
    # 而"主体抽错"恰恰是规则最弱的一环（`较期初增加9.59%` → 「初增加」）。
    # 实测全量送检把开发集主体从 0.89 推到 0.96、留出集 0.83 → 0.93，
    # 成本约 ¥0.03/万字，延迟 ~45 秒（4 并发）—— 换来的是"语义判断交给模型"。
    extract_only_empty: bool = False
    # 体裁路由（自诊断，不是体裁白名单）：规则覆盖度过低时，把整份文档交给模型。
    # 判据见 `records._should_route_llm`：文档够长、数字够多、但规则每千字
    # 抽到的事实 < 2 条 —— 说明这个版式规则没认出来。
    extract_auto: bool = False
    # 碎片段带上文（最近一个小标题）。产品参数页、表单、规格表是「标签在上、数值在下」，
    # 只送单句模型看不到标签 → 主体全丢（实测技术规格 140 条数值、117 条主体未指明）。
    # 只给"短且无句末标点"的碎片段配上文，叙述型文档的完整句子不受影响。
    extract_context: bool = True
    # 并发请求数。串行时 6743 字的文档要 63 秒（45 次请求 × 1.4s），
    # 4 路并发降到 15 秒上下。再高容易撞限流（实测遇到过 429）。
    extract_concurrency: int = 4
    # 请求级模型预设。只含 id / label / base_url / model，密钥仍用 llm.api_key 或环境变量。
    presets: list = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return bool(self.enabled and self.base_url and self.api_key and self.model)

    @property
    def credentials_ready(self) -> bool:
        """接口地址、密钥和模型名是否齐全。不看摘要/抽取等功能开关。"""
        return bool(self.base_url and self.api_key and self.model)

    @property
    def subject_ready(self) -> bool:
        return bool(self.subject_resolve and self.base_url and self.api_key and self.model)

    @property
    def extract_ready(self) -> bool:
        return bool(self.extract_resolve and self.base_url and self.api_key and self.model)

    @property
    def table_ready(self) -> bool:
        """表格结构解析可用？独立于 extract_resolve —— 两件事的成本模型不同。"""
        return bool(self.table_resolve and self.base_url and self.api_key and self.model)

    @property
    def profile_ready(self) -> bool:
        """文档画像可用？"""
        return bool(self.profile_resolve and self.base_url and self.api_key and self.model)

    @classmethod
    def from_env(cls) -> "LLMConfig":
        return cls(
            enabled=os.getenv("DOCVIZ_LLM_ENABLED", "0").lower() in ("1", "true", "yes"),
            base_url=os.getenv("DOCVIZ_LLM_BASE_URL", "").strip(),
            api_key=os.getenv("DOCVIZ_LLM_API_KEY", "").strip(),
            model=os.getenv("DOCVIZ_LLM_MODEL", "").strip(),
            timeout=float(os.getenv("DOCVIZ_LLM_TIMEOUT", "60") or 60),
            subject_resolve=os.getenv("DOCVIZ_LLM_SUBJECT", "0").lower()
            in ("1", "true", "yes"),
            subject_auto=os.getenv("DOCVIZ_LLM_SUBJECT_AUTO", "0").lower()
            in ("1", "true", "yes"),
            extract_resolve=os.getenv("DOCVIZ_LLM_EXTRACT", "0").lower()
            in ("1", "true", "yes"),
            # 全量送检：规则抽到的句子也送模型复核主体。默认关（成本），
            # 打开后模型成为**主抽取器**而非补漏器 —— 这是"提高 LLM 比重"的开关。
            extract_only_empty=os.getenv("DOCVIZ_LLM_EXTRACT_FULL", "0").lower()
            not in ("1", "true", "yes"),
            extract_context=os.getenv("DOCVIZ_LLM_EXTRACT_CTX", "1").lower()
            not in ("0", "false", "no"),
            extract_auto=os.getenv("DOCVIZ_LLM_EXTRACT_AUTO", "0").lower()
            in ("1", "true", "yes"),
        )


@dataclass
class Config:
    # 服务
    host: str = "127.0.0.1"
    port: int = 8770
    # 限额（大文件保护）
    max_upload_mb: int = 50
    max_pages: int = 2000          # PDF 最多解析页数
    # 扫描件 OCR 的页数上限。OCR 每页 2–5 秒，186 页要 10 分钟以上，用户等不起。
    # 超出的页在报告里明确说明"只处理了前 N 页"，不静默截断。
    ocr_max_pages: int = 30
    max_chars: int = 2_000_000     # 正文最多参与分析的字符数
    min_text_chars: int = 20       # 低于此值判定为"解析不到正文"
    # 解析
    keep_code_blocks: bool = False  # Markdown 代码块是否计入正文
    # 分析
    top_keywords: int = 30
    top_phrases: int = 20
    top_entities: int = 12
    wordcloud_size: int = 120
    max_vocab: int = 8000
    ngram_max: int = 4
    co_window: int = 5
    # 图表规划（结论驱动）
    max_chart_findings: int = 12     # 最多出几张"自动发现"的图
    # 9 → 12。财报这类信息密度高的文档，9 张配额下财务排行图只能进 1 张，
    # 其余全是"主体类型构成""关键词共现"这类文本层图 ——
    # 读者看不到"营业收入/成本/费用谁高谁低"，而那才是这份文档最该说的。
    # 每张图仍要过显著性门槛（0.15），不是硬塞。
    min_finding_salience: float = 0.20
    # 输出
    output_dir: Path = OUTPUT_DIR
    inline_assets: bool = True      # 报告内联 ECharts，产出真正独立的单文件
    # 每张图下面的"文字解读"档位：
    #   off  = 只留图 + 口径行（口径是读懂图所必需，不随解读关闭）
    #   rule = 图 + 口径 + 规则生成的结论句（默认，零成本、零幻觉）
    #   llm  = 在 rule 结论的基础上让模型润色成一两句通顺中文，
    #          但只能复述图里已经出现的数，出现新数字即弃用并回退 rule
    narration: str = "rule"
    # 增强
    llm: LLMConfig = field(default_factory=LLMConfig.from_env)

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        """支持用 config.json 覆盖默认值，缺失则用环境变量与默认值。"""
        cfg = cls()
        if path:
            p = Path(path)
            if p.exists():
                raw = json.loads(p.read_text(encoding="utf-8"))
                for k, v in raw.items():
                    if k == "llm":
                        for kk, vv in v.items():
                            setattr(cfg.llm, kk, vv)
                    elif hasattr(cfg, k):
                        setattr(cfg, k, v)
        else:
            default = BASE_DIR / "config.json"
            if default.exists():
                return cls.load(default)
        return cfg



def public_llm_presets(cfg: "Config") -> list[dict]:
    """给网页的预设列表：不含 api_key。按 id / model 去重。"""
    out: list[dict] = []
    seen_ids: set[str] = set()
    seen_models: set[str] = set()
    for item in getattr(cfg.llm, "presets", None) or []:
        if not isinstance(item, dict):
            continue
        pid = str(item.get("id") or "").strip()
        if not pid:
            continue
        model = str(item.get("model") or "")[:80].strip()
        model_key = model.lower()
        if pid in seen_ids:
            continue
        if model_key and model_key in seen_models:
            continue
        seen_ids.add(pid)
        if model_key:
            seen_models.add(model_key)
        out.append({
            "id": pid,
            "label": str(item.get("label") or pid)[:80],
            "model": model,
        })
    return out


def apply_llm_request(cfg: "Config", preset_id: str = "", model_id: str = "",
                      base_url: str = "", api_key: str = "") -> str | None:
    """按本次请求覆盖 model / base_url / api_key。不写回配置文件。

    返回错误文案；None 表示已应用（或参数都空）。
    自定义地址与密钥只作用于本次请求对象，不会覆盖磁盘上的中继配置。
    """
    preset_id = (preset_id or "").strip()
    model_id = (model_id or "").strip()
    custom_url = (base_url or "").strip()
    custom_key = (api_key or "").strip()
    if preset_id:
        hit = None
        for item in getattr(cfg.llm, "presets", None) or []:
            if isinstance(item, dict) and str(item.get("id") or "").strip() == preset_id:
                hit = item
                break
        if hit is None:
            return f"未知的模型预设：{preset_id}"
        if str(hit.get("base_url") or "").strip():
            cfg.llm.base_url = str(hit["base_url"]).strip()
        if str(hit.get("model") or "").strip():
            cfg.llm.model = str(hit["model"]).strip()
    if custom_url:
        if not (custom_url.startswith("http://") or custom_url.startswith("https://")):
            return "自定义接口地址必须以 http:// 或 https:// 开头"
        cfg.llm.base_url = custom_url[:300]
    if custom_key:
        cfg.llm.api_key = custom_key[:256]
    if model_id:
        cfg.llm.model = model_id[:80]
    return None


CONFIG = Config.load()
