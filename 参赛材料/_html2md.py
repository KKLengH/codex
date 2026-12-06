"""把案例报告的 HTML 转成平台编辑器能直接粘贴的 Markdown。

平台编辑区是 Markdown（截图里那个下拉框写着 Markdown），
右侧的上传框只接受"给 AI 助手的参考资料"，不是正文入口。

两个必须处理对的点：
1. **rowspan**：Markdown 没有合并单元格，续行必须**在对应列补空**。
   若把空补在行尾，整行会左移一格 —— 数字还在、图还画得出来，
   但每个数都挂错名字，比缺失更糟。
2. **嵌套 div**：`find/callout/hyp` 内部还有一个 `<div class="h">`，
   非贪婪匹配会在内层 `</div>` 处截断，导致标签与正文分家。
   先做一遍预替换，把它们压成单层自定义标签。
"""
from __future__ import annotations

import html
import re
from pathlib import Path

SRC = Path(__file__).with_name("04_案例分析报告.html")
DST = Path(__file__).with_name("05_案例正文.md")

CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
          "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def strip_tags(x: str) -> str:
    x = re.sub(r"<br\s*/?>", " ", x)
    x = re.sub(r"</?b>|</?strong>", "**", x)
    x = re.sub(r"<code>(.*?)</code>", r"`\1`", x, flags=re.S)
    x = re.sub(r"<[^>]+>", "", x)
    return html.unescape(x)


def clean(x: str) -> str:
    x = strip_tags(x)
    x = re.sub(r"[ \t\r\n]+", " ", x)
    return x.strip()


# ---------- 表格 ----------
def rows_of(chunk: str):
    """返回 [(cells, spans)]；spans[i]=n 表示该格纵向合并 n 行。"""
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", chunk, re.S):
        cells, spans = [], {}
        for td in re.finditer(r"<t[dh]([^>]*)>(.*?)</t[dh]>", tr, re.S):
            attrs, inner = td.group(1), td.group(2)
            cells.append(clean(inner))
            rs = re.search(r'rowspan="(\d+)"', attrs)
            if rs:
                spans[len(cells) - 1] = int(rs.group(1))
        rows.append((cells, spans))
    return rows


def build_grid(rows) -> list[list[str]]:
    """按 rowspan 展开成规整网格：续行在**合并列的位置**补空。"""
    grid, pending = [], {}          # pending: 列号 -> 还需占用的行数
    for cells, spans in rows:
        row = []
        for i, c in enumerate(cells):
            while len(row) in pending:      # 该列被上面的 rowspan 占着
                row.append("")
            row.append(c)
            if i in spans:
                pending[len(row) - 1] = spans[i]
        while len(row) in pending:
            row.append("")
        for k in list(pending):
            pending[k] -= 1
            if pending[k] <= 0:
                del pending[k]
        grid.append(row)
    return grid


def table_to_md(tbl_html: str) -> str:
    cap = re.search(r"<caption>(.*?)</caption>", tbl_html, re.S)
    caption = clean(cap.group(1)) if cap else ""
    head = re.search(r"<thead>(.*?)</thead>", tbl_html, re.S)
    body = re.search(r"<tbody>(.*?)</tbody>", tbl_html, re.S)
    head_rows = build_grid(rows_of(head.group(1))) if head else []
    body_rows = build_grid(rows_of(body.group(1))) if body else []
    if not head_rows:
        return ""
    ncol = max(len(r) for r in head_rows + body_rows)
    out = []
    if caption:
        out.append(f"**{caption}**\n")
    h = head_rows[0] + [""] * (ncol - len(head_rows[0]))
    out.append("| " + " | ".join(c.replace("|", "\\|") for c in h) + " |")
    out.append("|" + "|".join(["---"] * ncol) + "|")
    for r in body_rows:
        r = r + [""] * (ncol - len(r))
        out.append("| " + " | ".join(c.replace("|", "\\|") for c in r) + " |")
    return "\n".join(out)


# ---------- 嵌套 div 预替换 ----------
def flatten_boxes(src: str) -> str:
    def sub_callout(m):
        return f'<box kind="callout" label="{m.group(1)}">{m.group(2)}</box>'
    def sub_find(m):
        return f'<box kind="find" label="{m.group(1)}">{m.group(2)}</box>'
    def sub_hyp(m):
        return (f'<box kind="hyp" label="{m.group(1)}">{m.group(2)}</box>')

    src = re.sub(r'<div class="callout">\s*<div class="h">(.*?)</div>(.*?)</div>',
                 sub_callout, src, flags=re.S)
    src = re.sub(r'<div class="find">\s*<div class="h">(.*?)</div>(.*?)</div>',
                 sub_find, src, flags=re.S)
    src = re.sub(r'<div class="hyp">\s*<div class="t">(.*?)</div>\s*<div class="d">(.*?)</div>\s*</div>',
                 sub_hyp, src, flags=re.S)
    return src


def convert(src: str) -> str:
    src = flatten_boxes(src)
    out: list[str] = []

    h1 = re.search(r"<h1>(.*?)</h1>", src, re.S)
    subs = re.findall(r'<div class="sub"[^>]*>(.*?)</div>', src, re.S)
    title = clean(h1.group(1)) if h1 else ""
    subtitle = clean(subs[0]) if subs else ""
    tagline = clean(subs[1]) if len(subs) > 1 else ""

    out.append("# 案例名称\n")
    out.append(f"**{title}{subtitle}**\n")
    if tagline:
        out.append(f"*{tagline}*\n")

    body = src[src.find('<div class="abstract">'):]

    ab = re.search(r'<div class="abstract">(.*?)</div>\s*(?=<h2)', body, re.S)
    if ab:
        ps = re.findall(r"<p[^>]*>(.*?)</p>", ab.group(1), re.S)
        out.append("## 摘要\n")
        for p in ps:
            t = clean(p)
            if t and "关键词" not in t:
                out.append(t + "\n")
        kw = next((clean(p) for p in ps if "关键词" in p), "")
        if kw:
            out.append("## 关键词\n")
            out.append(re.sub(r"^\*\*关键词\*\*\s*", "", kw) + "\n")

    pos = body.find("<h2>")
    chunk = body[pos:] if pos >= 0 else ""
    tokens = re.finditer(
        r'<h2><span class="num">([一二三四五六七八九十])</span>(.*?)</h2>'
        r"|<h3>(.*?)</h3>"
        r"|<h4>(.*?)</h4>"
        r'|<box kind="(\w+)" label="([^"]*)">(.*?)</box>'
        r"|<table>(.*?)</table>"
        r"|<ul>(.*?)</ul>"
        r"|<ol>(.*?)</ol>"
        r"|<p([^>]*)>(.*?)</p>",
        chunk, re.S)

    for m in tokens:
        g = m.groups()
        if g[0]:
            out.append(f"## {CN_NUM.get(g[0], 0)} {clean(g[1])}\n")
        elif g[2] is not None:
            out.append(f"### {clean(g[2])}\n")
        elif g[3] is not None:
            out.append(f"#### {clean(g[3])}\n")
        elif g[4]:
            kind, label, inner = g[4], clean(g[5]), g[6]
            ps = [clean(p) for p in re.findall(r"<p[^>]*>(.*?)</p>", inner, re.S)]
            txt = " ".join(x for x in ps if x)
            if kind == "hyp":
                out.append(f"- **{label}** {txt}\n")
            elif kind == "callout":
                out.append(f"> **{label}**：{txt}\n")
            else:
                out.append(f"> **{label}**　{txt}\n")
        elif g[7] is not None:
            md = table_to_md(m.group(0))
            if md:
                out.append(md + "\n")
        elif g[8] is not None:
            for li in re.findall(r"<li>(.*?)</li>", g[8], re.S):
                out.append("- " + clean(li))
            out.append("")
        elif g[9] is not None:
            for i, li in enumerate(re.findall(r"<li>(.*?)</li>", g[9], re.S), 1):
                out.append(f"{i}. " + clean(li))
            out.append("")
        elif g[11] is not None:
            cls, t = g[10] or "", clean(g[11])
            if not t or "foot" in cls:
                continue
            if "note" in cls and not t.startswith("**"):
                t = "*" + t + "*"
            out.append(t)
            out.append("")

    text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() + "\n"


def main() -> int:
    md = convert(SRC.read_text(encoding="utf-8"))
    DST.write_text(md, encoding="utf-8")
    print(f"已写入 {DST}")
    print(f"  字符数 {len(md):,}")
    print(f"  表格 {len(re.findall(chr(124) + '-{3}', md))} 个")
    left = re.findall(r"<[a-zA-Z/][^>]{0,20}>", md)
    print(f"  残留 HTML 标签 {len(left)}：{left[:5]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
