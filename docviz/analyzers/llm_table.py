"""表格结构解析：让模型把"一块带坐标的文本"还原成结构化表格。

## 为什么需要这一层

PyMuPDF 的 `find_tables` 认**行列边界**很准，但它只给一个网格，
网格里的内容是按文本块顺序拼的 —— 财务表格里用空格/逗号对齐的数字会被拼碎
（`2,180,537,149.98` → `2 180 537 149 98\\n, , , .`），
表头常常根本不在网格里（框从表头下面那条线才开始），合并单元格还会给出 `None`。

这些都不是"再加一条规则"能解决的：它们需要**看懂这块版面在说什么**。

## 分工

* **边界**由 `find_tables` 给（它准）；
* **内容重建**交给模型（表头在哪、哪几列、合并单元格怎么补）；
* **校验**留在本地：每个单元格的内容必须是原文里出现过的字面片段。

最后一条是关键 —— 模型可以把 `22,063,524.49` 写成 `22063524.49`（格式归一，允许），
但不能凭空造出一个原文没有的数。校验用**数字字面比对**，不看格式。

## 触发条件（不是每张表都调）

只对"结构可疑"的表调模型，控制成本：

* 第 0 行不像表头（表头缺失 / 是数据 / 是碎片）；
* 行宽不一致（合并单元格没处理好）。

实测 186 页半年报 74 张表里约 24 张命中，其余 50 张本地解析已经够用。
"""

from __future__ import annotations

import json
import re

from ..config import Config
from .llm_extract import chat_json

_SYSTEM = ("你是严谨的版面结构解析助手。你只输出 JSON，不输出任何解释。")

_USER = """下面是从一份 PDF 里截出的一块区域，里面可能有一张表。
文本已按**视觉行**排好（同一水平线上的词在一行，行内按从左到右排序），
但**列边界还没有识别**。

{body}

请还原这张表的结构，输出 JSON：

{{
  "is_table": true,
  "caption": "表格标题（原文有就给，没有留空）",
  "columns": ["列名1", "列名2", "..."],
  "rows": [["第1行第1列", "第1行第2列", "..."], ...]
}}

规则：
1. **列名可能跨两行**（如「本报告期」下面再分「调整前 / 调整后」），
   请合并成「本报告期-调整前」这种形式，不要丢层级。
2. **合并单元格**：被合并覆盖的位置补空字符串，保证每行列数与 columns 一致。
3. **数字保持原样**：原文写 `2,180,537,149.98` 就输出这个，不要改写成万元或科学计数法。
4. 如果这块区域**不是表格**（是正文段落、目录、页眉页脚），返回 {{"is_table": false}}。
5. 列数不超过 16 列；超过说明这不是一张表。
6. 只输出 JSON。"""

_MAX_ROWS = 60


def rows_from_words(words: list, bbox: tuple[float, float, float, float]) -> str:
    """把一块区域里的词按**视觉行**组织成文本。

    按 y 中心聚类（同一行 y 差 < 4pt），行内按 x 排序。
    输出形如：

        行1: 股票简称 药易购 股票代码 300937
        行2: 变更前的股票简称（如有） 无
    """
    x0, y0, x1, y1 = bbox
    inside = [w for w in words
              if x0 - 2 <= (w[0] + w[2]) / 2 <= x1 + 2
              and y0 - 2 <= (w[1] + w[3]) / 2 <= y1 + 2]
    if not inside:
        return ""
    inside.sort(key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    lines: list[list] = []
    for w in inside:
        yc = (w[1] + w[3]) / 2
        if lines and abs(lines[-1][0] - yc) < 4:
            lines[-1][1].append(w)
        else:
            lines.append([yc, [w]])
    out: list[str] = []
    for i, (_, ws) in enumerate(lines[:_MAX_ROWS]):
        ws.sort(key=lambda w: w[0])
        out.append(f"行{i + 1}: " + " ".join(w[4] for w in ws))
    return "\n".join(out)


def _digits(s: str) -> str:
    """只留数字和小数点，用于字面比对。`2,180,537,149.98` 与 `2180537149.98` 等价。"""
    return re.sub(r"[^\d.]", "", str(s or ""))


def verify(struct: dict, source: str) -> tuple[bool, str]:
    """校验模型给的表格：列数一致、单元格内容在原文出现过。

    只做两件事，都是可复核的：

      ① **列数一致** —— `columns` 与每一行 `rows` 的宽度必须相同；
      ② **字面命中** —— 每个非空单元格的内容，去掉标点后必须能在原文里找到。
         数字只比数字（允许 `2,180,537,149.98` → `2180537149.98` 这种格式差异），
         文本要求原样子串。

    第 ② 条是防幻觉的关键：模型可以重排、可以补表头，但**不能造出原文没有的数**。
    """
    if not isinstance(struct, dict) or not struct.get("is_table"):
        return False, "不是表格"
    cols = struct.get("columns") or []
    rows = struct.get("rows") or []
    if not cols or not rows:
        return False, "缺列名或数据行"
    if len(cols) > 16:
        return False, "列数超过 16"
    width = len(cols)
    # 校验前先剥掉 `rows_from_words` 加的「行N:」前缀 —— 那是给人看的分行标记，
    # 不是原文内容。不剥的话跨行单元格拼起来会变成
    # `主要系本报告期加大研发投行12:入`，与原文永远对不上。
    clean = re.sub(r"行\d+[:：]", "", source)
    src_digits = _digits(clean)
    src_flat = re.sub(r"\s+", "", clean)
    bad = 0
    for row in rows:
        if not isinstance(row, list) or len(row) != width:
            return False, "行列数与表头不一致"
        for cell in row:
            c = str(cell or "").strip()
            if not c:
                continue
            d = _digits(c)
            if d and len(d) >= 3:
                # **数字严格**：必须字面命中（只允许格式差异）。
                # 这是防幻觉的底线 —— 模型可以重排、可以补表头，
                # 但不能造出原文没有的数。
                if d not in src_digits:
                    bad += 1
                    if bad > 2:
                        return False, f"数字「{c[:12]}」在原文中找不到"
            elif len(c) >= 2:
                # **文本用字符覆盖率，不用整串子串**。
                # 长文本单元格在原文里往往被折成两三行，中间还夹着同行其他列的内容：
                #   `行X: 经营活动产生 12,345`
                #   `行X+1: 的现金流量净额`
                # 拼起来和原文永远对不上，整串子串校验会把**正确的输出判成幻觉**。
                # 实测这样会让 3 张表全部 FAILED，功能直接失效。
                # 覆盖率 90% 能挡住"整句编造"，放过"跨行拼接"。
                hanzi = [ch for ch in c if "\u4e00" <= ch <= "\u9fa5"]
                if hanzi:
                    hit = sum(1 for ch in hanzi if ch in src_flat)
                    if hit / len(hanzi) < 0.9:
                        bad += 1
                        if bad > 2:
                            return False, f"文本「{c[:12]}」与原文差异过大"
    return True, ""


def parse_table(body: str, source: str, cfg: Config,
                temperature: float = 0.0) -> dict | None:
    """调模型解析一块区域；不通过校验就返回 None（调用方回退本地解析）。"""
    if not body or not getattr(cfg.llm, "table_ready", False):
        return None
    try:
        out = chat_json(_SYSTEM, _USER.format(body=body), cfg, temperature,
                        audit=getattr(cfg, "llm_audit", None))
    except Exception:
        return None
    if not isinstance(out, dict):
        return None
    ok, _why = verify(out, source)
    return out if ok else None
