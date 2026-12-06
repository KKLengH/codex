"""表格类输入的公共结构还原：Excel 与 CSV 共用同一套判据。

**为什么单独一个模块**：这两种输入都是"已经带着行列的网格"，没有版面分析问题，
真正决定结论质量的是同一组判断 —— 表头在哪、多行表头怎么合并、单位怎么继承、
空行分隔的多张表怎么切。**这些判据只能有一份**：分成两份写，改一处忘一处，
两边就会给出不同的列名，而列名错了图照样画得出来（项目已经吃过 9 次亏）。

判据本身仍然复用事实层的 `_looks_header` / `looks_numeric`，不在这里另写。
"""

from __future__ import annotations

import re

MAX_HEADER_LEN = 16        # 与 `_looks_header` 的单格长度上限保持一致
MAX_HEADER_ROWS = 3        # 多行表头最多合并几层

_UNIT_RE = re.compile(r"^\s*单位\s*[:：]?\s*(.{1,12}?)\s*$")
_HAS_UNIT = re.compile(r"[（(][^（()）]{1,10}[)）]")


_ROSTER_HEADER_MARKS = (
    "单位", "学校", "高校", "院校", "课题", "题目", "项目名称",
    "申请人", "负责人", "申报人", "学科", "类别", "类型", "资助",
)


def _row_has_roster_header_marks(row: list[str]) -> bool:
    """第一行已经是名单表头时，后面的短文本数据行不应再被当成多行表头。"""
    blob = "".join(str(c or "") for c in row)
    return sum(1 for mark in _ROSTER_HEADER_MARKS if mark in blob) >= 2


def looks_header(row: list[str]) -> bool:
    """复用事实层的表头判据。

    **不在这里另写一份**：`_looks_header` 里"整行全数值才算数据行""允许以年份
    为表头"这些判据是表格解析的核心资产，复制一份必然漂移。
    延迟导入是为了避免 extractors → planner 的模块级依赖。
    """
    from ..planner.records import _looks_header as impl
    return impl(row)


def looks_numeric(value: str) -> bool:
    from ..planner.records import looks_numeric as impl
    return impl(value)


def trim_empty_cols(grid: list[list[str]]) -> list[list[str]]:
    """去掉尾部全空的列（Excel 的 `max_column` 常被格式撑大，CSV 也可能多尾逗号）。"""
    width = 0
    for r in grid:
        for j, c in enumerate(r):
            if c.strip():
                width = max(width, j + 1)
    return [r[:width] for r in grid] if width else []


def segments(raw: list[list[str]]) -> list[list[int]]:
    """按**全空行**把网格切成若干段。

    同一张工作表 / 同一个 CSV 里放"资产负债表 / 利润表 / 现金流量表"是常规做法，
    不切段的话第二张表的表头会变成第一张表的数据行 —— 错位，且照样画得出图。
    """
    segs: list[list[int]] = []
    cur: list[int] = []
    for i, r in enumerate(raw):
        if any(c.strip() for c in r):
            cur.append(i)
        elif cur:
            segs.append(cur)
            cur = []
    if cur:
        segs.append(cur)
    return segs


def flatten_header(rows: list[list[str]]) -> list[str]:
    """把多行表头压成一行：`本报告期 / 营业收入`。

    相邻重复要去掉：合并单元格填充后，`本报告期` 会在两列各出现一次，
    直接拼会得到 `本报告期/本报告期/营业收入`。

    **空列保留空串，不在这里补 `列N`** —— 调用方要先按数据裁掉尾列，
    补名字会让"这一列其实是空的"这个事实消失（同一张工作表常常是
    5 列的财务表 + 3 列的地区表，按 5 列对齐就会多出 `列4/列5`）。
    """
    width = max(len(r) for r in rows)
    names: list[str] = []
    for j in range(width):
        parts: list[str] = []
        for r in rows:
            v = (r[j] if j < len(r) else "").strip()
            if v and (not parts or parts[-1] != v):
                parts.append(v)
        names.append("/".join(parts))
    return names


def name_header(names: list[str]) -> list[str]:
    """空列补 `列N`，重名列加序号。

    **重名必须拆开**：记录集是 dict，同名列会互相覆盖 ——
    两张表都有"金额"列时，后一列的数会静默盖掉前一列。
    """
    out = [n if n else f"列{j + 1}" for j, n in enumerate(names)]
    seen: dict[str, int] = {}
    for j, n in enumerate(out):
        if n in seen:
            seen[n] += 1
            out[j] = f"{n}({seen[n]})"
        else:
            seen[n] = 1
    return out


def find_unit(title_rows: list[str], header: list[str]) -> str:
    """找表级单位（`单位：万元`）。找到后补进列名，否则图里没有量纲。"""
    for t in title_rows:
        m = _UNIT_RE.match(t)
        if m and m.group(1):
            return m.group(1)
    for h in header:
        m = _UNIT_RE.match(h)
        if m and m.group(1):
            return m.group(1)
    return ""


def apply_unit(header: list[str], data: list[list[str]], unit: str) -> list[str]:
    """给**数值列**的列名补上单位：`营业收入` → `营业收入（万元）`。

    三条限制都是踩出来的：
    * 只补数值列 —— 名称列补上"万元"是胡说；
    * **比例列不补** —— `单位：万元` 管的是金额列，套到 `占比 61.5%` 头上会得到
      `占比（万元）`：名错了、数还是对的，图照样画得出来，比漏抽更隐蔽；
    * 补完不超过 `MAX_HEADER_LEN` —— 超了会让 `_looks_header` 把整行表头判成
      数据行，列名反而全部退化成 `列1/列2`。
    """
    if not unit:
        return header
    out: list[str] = []
    for j, h in enumerate(header):
        if not h or _HAS_UNIT.search(h) or len(h) + len(unit) + 2 > MAX_HEADER_LEN:
            out.append(h)
            continue
        vals = [r[j] for r in data if j < len(r) and r[j].strip()]
        if not vals:
            out.append(h)
            continue
        pct = sum(1 for v in vals if v.rstrip().endswith(("%", "％")))
        if pct >= len(vals) * 0.6:
            out.append(h)
            continue
        if sum(1 for v in vals if looks_numeric(v)) >= len(vals) * 0.6:
            out.append(f"{h}（{unit}）")
        else:
            out.append(h)
    return out


def build_table(rows_raw: list[list[str]], rows_filled: list[list[str]] | None = None
                ) -> tuple[list[list[str]] | None, list[str]]:
    """把一段行变成 (表格网格, 标题行文本)。网格第 0 行是表头。

    `rows_raw`：**原样**网格，用来判断"这一行是不是标题"—— 合并单元格只有
    左上角有值，标题行（`2026年半年度报告` 横跨 8 列）在原样网格里只有 1 个非空格。
    `rows_filled`：合并单元格向下/向右填充后的网格，才是数据。
    纵向合并的类别列（`华东地区` 跨 3 行）不填充，第 2、3 行就丢了分类。
    CSV 没有合并单元格，传 None 即可。
    """
    rows_f = rows_filled if rows_filled is not None else rows_raw
    if len(rows_raw) < 2:
        return None, []

    # 1) 开头的单格行是标题（表名 / `单位：万元`）
    titles: list[str] = []
    i = 0
    while i < len(rows_raw) - 1:
        nonempty = [c for c in rows_raw[i] if c.strip()]
        if len(nonempty) <= 1:
            titles.append(nonempty[0].strip() if nonempty else "")
            i += 1
        else:
            break
    body_f = rows_f[i:]
    if len(body_f) < 2:
        return None, titles

    # 2) 表头层数：从第一行起，连续"像表头"的行（最多 3 层）
    n_head = 0
    for k in range(min(MAX_HEADER_ROWS, len(body_f) - 1)):
        if not looks_header(body_f[k]):
            break
        if (
            k > 0
            and n_head >= 1
            and _row_has_roster_header_marks(body_f[0])
            and not _row_has_roster_header_marks(body_f[k])
        ):
            break
        n_head = k + 1

    if n_head == 0:
        # 整段没有表头（纯数据表）：列名只能是 列1..列N
        width = max((len([c for c in r if c.strip()]) for r in body_f), default=0)
        if width < 2:
            return None, titles
        raw_names = ["" for _ in range(width)]
        data = body_f
    else:
        raw_names = flatten_header(body_f[:n_head])
        data = body_f[n_head:]

    # 3) 按表头宽度对齐，丢全空行
    width = len(raw_names)
    if width < 2:
        return None, titles
    clean: list[list[str]] = []
    for r in data:
        r = (r + [""] * width)[:width]
        if any(c.strip() for c in r):
            clean.append(r)
    if not clean:
        return None, titles

    # 4) 裁掉整列为空的尾列。同一张工作表里"5 列财务表 + 3 列地区表"很常见，
    #    按整表宽度对齐会让地区表多出 `列4/列5` —— 图里就多两列空维度。
    if any(n.strip() for n in raw_names):
        keep = width
        while keep > 1 and not raw_names[keep - 1].strip() \
                and not any(r[keep - 1].strip() for r in clean):
            keep -= 1
        if keep < 2:
            return None, titles
        raw_names = raw_names[:keep]
        clean = [r[:keep] for r in clean]

    header = name_header(raw_names)
    header = apply_unit(header, clean, find_unit(titles, header))
    return [header] + clean, titles
