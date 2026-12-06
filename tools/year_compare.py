"""跨年度对比：多份立项名单 → 一份对比报告。

## 为什么单独一个工具，不塞进单文档流程

`analyze_file()` 是**单文档**管线：一份文档进，一份报告出。
"往年对比"需要**两份以上**的文档，硬塞进去会让整个架构变乱
（每份文档都要问"你的对比基准是谁"）。

所以做成独立命令：

    python tools/year_compare.py 2023.pdf:2023 2024.pdf:2024 -o 对比.html

## 一条铁律：必须先归一化

实测 2023 年度项目 3,578 项、2024 一般项目 2,765 项，**相差 23%**。
直接比绝对词频，所有词都"跌"，得出的结论全是错的。

所以对比一律用**每千项出现次数**（‰），并在报告里写明归一方式。
"""

from __future__ import annotations

import argparse
import html
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docviz.analyzers.entities import extract_entities          # noqa: E402
from docviz.analyzers.roster_insight import (                   # noqa: E402
    _merge_affiliates, _phrases, _tokenize,
)
from docviz.config import Config                                # noqa: E402
from docviz.extractors import extract_file                      # noqa: E402
from docviz.planner import build_recordsets                     # noqa: E402


def load_one(path: str, cfg) -> dict:
    """读一份名单，取出对比需要的东西。"""
    m = extract_file(path, cfg)
    ents = extract_entities(m, cfg)
    tables = [r for r in build_recordsets(m, ents, {"entities": ents}, cfg)
              if r.source == "table"]
    if not tables:
        raise SystemExit(f"{path}：没读到表格")
    rs = tables[0]
    cols = list(rs.columns or [])
    types = getattr(rs, "types", {}) or {}

    def pick(*keys: str) -> str:
        for c in cols:
            if any(k in c for k in keys):
                return c
        return ""

    title_col = pick("课题名称", "项目名称", "题目", "名称")
    disc_col = pick("学科", "门类")
    unit_col = pick("单位", "学校", "高校", "院校")

    words: Counter = Counter()
    if title_col:
        for r in rs.rows:
            s = str(r.get(title_col, ""))
            # **短语 + 名词都统计。** 只用名词会丢掉 `治理`/`创新` 这类
            # 被 jieba 标成动词的真概念；只用短语会丢掉 `人工智能` 这类单词概念。
            # 两边都算，同一个词在两边都出现就重复计数 —— 但对比是**同口径**的，
            # 涨跌幅不受影响。
            for w in _tokenize(s):
                words[w] += 1
            for w in _phrases(s):
                words[w] += 1
    discs: Counter = Counter()
    if disc_col:
        for r in rs.rows:
            v = str(r.get(disc_col, "")).strip()
            if v:
                discs[v] += 1
    units: Counter = Counter()
    if unit_col:
        for r in rs.rows:
            v = _merge_affiliates(str(r.get(unit_col, "")).strip())
            if v:
                units[v] += 1

    return {"n": len(rs.rows), "words": words, "discs": discs,
            "units": units, "rs": rs, "title_col": title_col,
            "disc_col": disc_col, "unit_col": unit_col}


def compare(data: dict[str, dict], top_n: int = 20) -> dict:
    """算年度之间的变化。**全部用每千项出现次数（‰）归一。**"""
    # **用插入顺序，不用 sorted()。**
    # `sorted()` 按 unicode 排中文：`对`(U+5BF9) < `本`(U+672C)，
    # 于是"本年 vs 对比年"会被排成"对比年 → 本年"，涨跌方向整个反过来。
    # 命令行传参的顺序本来就是时间顺序，保持插入顺序更可靠。
    years = list(data)
    if len(years) < 2:
        raise SystemExit("至少要两份不同年度的名单才能对比")
    first, last = years[0], years[-1]

    # 热点词涨跌
    a, b = data[first], data[last]
    words = []
    for w, n in b["words"].items():
        pv = a["words"].get(w, 0)
        if pv < 10 or n < 10:          # 太少的不稳，不报
            continue
        ra, rb = pv / a["n"] * 1000, n / b["n"] * 1000
        words.append({"word": w, "prev": pv, "cur": n,
                      "rate_prev": round(ra, 1), "rate_cur": round(rb, 1),
                      "delta": round((rb - ra) / ra * 100) if ra else 0})
    rising = sorted(words, key=lambda x: -x["delta"])[:top_n]
    falling = sorted(words, key=lambda x: x["delta"])[:top_n]

    # 学科结构变化（按占比，同样归一）
    disc_rows = []
    for d in set(a["discs"]) | set(b["discs"]):
        ra = a["discs"].get(d, 0) / a["n"] * 100
        rb = b["discs"].get(d, 0) / b["n"] * 100
        disc_rows.append({"disc": d, "n_prev": a["discs"].get(d, 0),
                          "n_cur": b["discs"].get(d, 0),
                          "pct_prev": round(ra, 1), "pct_cur": round(rb, 1),
                          "delta": round(rb - ra, 1)})
    disc_rows.sort(key=lambda x: -x["n_cur"])

    # 单位排名变化（只看两年都在前 50 的）
    top_a = {k: i + 1 for i, (k, _) in enumerate(a["units"].most_common(50))}
    top_b = {k: i + 1 for i, (k, _) in enumerate(b["units"].most_common(50))}
    unit_rows = []
    for u, rk in top_b.items():
        if u in top_a:
            unit_rows.append({"unit": u, "rank_prev": top_a[u], "rank_cur": rk,
                              "n_prev": a["units"][u], "n_cur": b["units"][u],
                              "delta": top_a[u] - rk})
    unit_rows.sort(key=lambda x: -abs(x["delta"]))

    return {"years": years, "first": first, "last": last,
            "n_first": a["n"], "n_last": b["n"],
            "rising": rising, "falling": falling,
            "discs": disc_rows, "units": unit_rows[:top_n]}


def render(cmp: dict, out: Path) -> None:
    def esc(s):
        return html.escape(str(s))

    def rows_words(items):
        return "".join(
            f"<tr><td>{esc(x['word'])}</td>"
            f"<td class='n'>{x['rate_prev']}</td><td class='n'>{x['rate_cur']}</td>"
            f"<td class='n {'up' if x['delta'] > 0 else 'down'}'>{x['delta']:+d}%</td></tr>"
            for x in items)

    def rows_discs(items):
        return "".join(
            f"<tr><td>{esc(x['disc'])}</td>"
            f"<td class='n'>{x['n_prev']}</td><td class='n'>{x['n_cur']}</td>"
            f"<td class='n'>{x['pct_prev']}%</td><td class='n'>{x['pct_cur']}%</td>"
            f"<td class='n {'up' if x['delta'] > 0 else 'down'}'>{x['delta']:+.1f}pp</td></tr>"
            for x in items)

    def rows_units(items):
        return "".join(
            f"<tr><td>{esc(x['unit'])}</td>"
            f"<td class='n'>{x['rank_prev']}</td><td class='n'>{x['rank_cur']}</td>"
            f"<td class='n'>{x['n_prev']}</td><td class='n'>{x['n_cur']}</td>"
            f"<td class='n {'up' if x['delta'] > 0 else 'down'}'>{x['delta']:+d}</td></tr>"
            for x in items)

    a, b = cmp["first"], cmp["last"]
    body = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{esc(a)} vs {esc(b)} 对比</title>
<style>
:root{{--ink:#1a1a1a;--ink2:#555;--ink3:#888;--line:#e5e2dc;--paper:#faf9f6;--accent:#a8442a}}
*{{box-sizing:border-box}}
body{{margin:0;padding:48px 32px 80px;background:var(--paper);color:var(--ink);
font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;line-height:1.7}}
.wrap{{max-width:960px;margin:0 auto}}
h1{{font-family:Georgia,"Songti SC",serif;font-size:30px;margin:0 0 8px;font-weight:600}}
.sub{{color:var(--ink3);font-size:13px;margin-bottom:8px}}
.warn{{background:#fff8f0;border-left:3px solid var(--accent);padding:14px 18px;
font-size:13px;color:var(--ink2);margin:24px 0}}
h2{{font-family:Georgia,"Songti SC",serif;font-size:20px;margin:44px 0 6px;
padding-top:22px;border-top:1px solid var(--line);font-weight:600}}
.note{{font-size:12px;color:var(--ink3);margin:0 0 12px}}
table{{width:100%;border-collapse:collapse;font-size:13px;margin-top:8px}}
th{{text-align:left;font-weight:500;color:var(--ink3);font-size:11.5px;
padding:8px;border-bottom:1px solid var(--line);letter-spacing:.05em}}
td{{padding:7px 8px;border-bottom:1px solid var(--line);color:var(--ink2)}}
td.n{{text-align:right;font-variant-numeric:tabular-nums;font-family:Georgia,serif}}
td.up{{color:#a8442a}} td.down{{color:#3a6b52}}
tr:last-child td{{border-bottom:none}}
</style></head><body><div class="wrap">
<h1>科研立项年度对比</h1>
<div class="sub">{esc(a)} 与 {esc(b)} 两年度名单的结构变化</div>

<div class="warn">
<b>口径说明（必读）</b><br>
{esc(a)} 共 <b>{cmp['n_first']:,}</b> 项，{esc(b)} 共 <b>{cmp['n_last']:,}</b> 项，
总量相差 <b>{abs(cmp['n_last'] / cmp['n_first'] - 1) * 100:.0f}%</b>。
所以下面所有对比<strong>一律按「每千项出现次数（‰）」归一</strong>，
不比绝对条数 —— 直接比条数会让所有词都"下跌"，结论全错。<br>
另外两年度覆盖的项目类别可能不同（如年度项目 vs 一般项目），
<b>学科结构和单位排名可横向参考，绝对数不可直接相减</b>。
</div>

<h2>研究热点：{esc(b)} 相对 {esc(a)} 上升最多</h2>
<p class="note">单位：每千项出现次数。只统计两年都 ≥10 次的词，避免长尾噪声。</p>
<table><thead><tr><th>词</th><th style="text-align:right">{esc(a)} ‰</th>
<th style="text-align:right">{esc(b)} ‰</th><th style="text-align:right">变化</th></tr></thead>
<tbody>{rows_words(cmp['rising'])}</tbody></table>

<h2>研究热点：下降最多</h2>
<table><thead><tr><th>词</th><th style="text-align:right">{esc(a)} ‰</th>
<th style="text-align:right">{esc(b)} ‰</th><th style="text-align:right">变化</th></tr></thead>
<tbody>{rows_words(cmp['falling'])}</tbody></table>

<h2>学科结构变化</h2>
<p class="note">按各学科占比（%）比较，不受总量差异影响。</p>
<table><thead><tr><th>学科</th><th style="text-align:right">{esc(a)}</th>
<th style="text-align:right">{esc(b)}</th><th style="text-align:right">{esc(a)} 占比</th>
<th style="text-align:right">{esc(b)} 占比</th><th style="text-align:right">变化</th></tr></thead>
<tbody>{rows_discs(cmp['discs'])}</tbody></table>

<h2>单位排名变化</h2>
<p class="note">只列两年都在前 50 的单位，按名次变动绝对值排序。</p>
<table><thead><tr><th>单位</th><th style="text-align:right">{esc(a)} 名次</th>
<th style="text-align:right">{esc(b)} 名次</th><th style="text-align:right">{esc(a)}</th>
<th style="text-align:right">{esc(b)}</th><th style="text-align:right">名次变动</th></tr></thead>
<tbody>{rows_units(cmp['units'])}</tbody></table>

</div></body></html>"""
    out.write_text(body, encoding="utf-8")
    print(f"报告已生成：{out}")


def main() -> int:
    ap = argparse.ArgumentParser(description="科研立项年度对比")
    ap.add_argument("docs", nargs="+", help="形如 2023.pdf:2023 2024.pdf:2024")
    ap.add_argument("-o", "--out", default="年度对比.html")
    args = ap.parse_args()

    cfg = Config.load()
    data: dict[str, dict] = {}
    for spec in args.docs:
        path, _, year = spec.rpartition(":")
        if not path:
            path, year = spec, Path(spec).stem
        print(f"读取 {year}：{path}")
        one = load_one(path, cfg)
        print(f"  {one['n']:,} 项")
        # **同一年度可以有多份文件**（国社科把重点/一般/青年分成三个 PDF）。
        # 不合并的话，"2025 年"会被最后一份覆盖，只剩青年项目。
        if year in data:
            base = data[year]
            base["n"] += one["n"]
            base["words"].update(one["words"])
            base["discs"].update(one["discs"])
            base["units"].update(one["units"])
            print(f"  → 合并进 {year}，累计 {base['n']:,} 项")
        else:
            data[year] = one
    cmp = compare(data)
    render(cmp, Path(args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
