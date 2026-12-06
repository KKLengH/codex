"""多文件合并：把同一批名单（如教育部 6 份 PDF）合成一份全景报告。

## 为什么需要

教育部 2025 年度的立项名单是**六个 PDF**：一般项目、西部边疆、新疆、西藏、
专项·理论体系、专项·辅导员。单份分析只能看到"这一份里有什么"，
看不到"教育部这一年总共立了多少、学科怎么分布"。

原来的做法是手工合并 CSV，但那不是产品。

## 核心难点：列结构不一样

| 文件 | 列 |
|---|---|
| 一般项目 / 西部 / 新疆 | 7 列（含学科门类、项目类别） |
| 专项·理论体系 / 辅导员 | 5 列（**没有学科列**） |

**不能硬并**：5 列的表并进 7 列，学科列会全是空值，学科分布直接被稀释。

做法：**按列签名分组**。同签名的合并，不同签名各自成组；
报告里以"最大且含学科列的那组"为主分析，其余作为附表。

## 口径

* 合并后每条记录带 `来源文件` 列，报告里可追溯
* 组内行数、组间关系都写进报告，**不隐藏任何一份文件**
"""

from __future__ import annotations

import argparse
import html
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docviz.analyzers.entities import extract_entities          # noqa: E402
from docviz.analyzers.roster_insight import build_roster_insights  # noqa: E402
from docviz.config import Config                                # noqa: E402
from docviz.extractors import extract_file                      # noqa: E402
from docviz.planner import build_recordsets                     # noqa: E402
from docviz.planner.records import RecordSet                    # noqa: E402


def load_tables(path: str, cfg) -> tuple[str, list[RecordSet]]:
    """读一份文档，返回它的表格记录集。"""
    m = extract_file(path, cfg)
    ents = extract_entities(m, cfg)
    rss = build_recordsets(m, ents, {"entities": ents}, cfg)
    return Path(path).stem, [r for r in rss if r.source == "table"]


def merge(paths: list[str], cfg, focus: tuple[str, ...] = ()) -> dict:
    """按列签名分组，组内合并。

    `focus` 传学科名时，只保留这些学科的行 —— 这是"经管类专项"的实现方式：
    同一批文件，换个筛选条件就是另一份报告，不用重新提取。
    """
    groups: dict[tuple, dict] = {}
    for p in paths:
        stem, tables = load_tables(p, cfg)
        for rs in tables:
            sig = tuple(rs.columns)
            g = groups.setdefault(sig, {"columns": list(rs.columns),
                                        "types": dict(rs.types),
                                        "rows": [], "files": []})
            g["files"].append((stem, len(rs.rows)))
            for r in rs.rows:
                if focus:
                    disc = next((str(r.get(c, "")).strip() for c in rs.columns
                                 if "学科" in c), "")
                    if disc not in focus:
                        continue
                row = dict(r)
                row["来源文件"] = stem
                g["rows"].append(row)

    out = []
    for sig, g in groups.items():
        if not g["rows"]:
            continue
        cols = g["columns"] + ["来源文件"]
        rs = RecordSet(name="合并名单", source="table", columns=cols,
                       rows=g["rows"], types={**g["types"], "来源文件": "category"})
        out.append({"rs": rs, "files": g["files"], "columns": g["columns"]})
    # 主组：行数最多、且含"学科"列
    out.sort(key=lambda x: (not any("学科" in c for c in x["columns"]),
                            -len(x["rs"].rows)))
    return {"groups": out, "total": sum(len(x["rs"].rows) for x in out)}


def _to_compare_shape(rs) -> dict:
    """把合并后的 RecordSet 转成 year_compare 需要的形状。"""
    from docviz.analyzers.roster_insight import _merge_affiliates, _phrases, _tokenize

    cols = list(rs.columns or [])
    title = next((c for c in cols if "名称" in c or "题目" in c), "")
    disc = next((c for c in cols if "学科" in c), "")
    unit = next((c for c in cols if "单位" in c or "学校" in c), "")
    words: Counter = Counter()
    discs: Counter = Counter()
    units: Counter = Counter()
    for r in rs.rows:
        if title:
            s = str(r.get(title, ""))
            for w in _tokenize(s):
                words[w] += 1
            for w in _phrases(s):
                words[w] += 1
        if disc:
            v = str(r.get(disc, "")).strip()
            if v:
                discs[v] += 1
        if unit:
            v = _merge_affiliates(str(r.get(unit, "")).strip())
            if v:
                units[v] += 1
    return {"n": len(rs.rows), "words": words, "discs": discs, "units": units}


def _do_compare(main_rs, other_paths: list[str], cfg) -> dict:
    """本年（合并后） vs 对比年度（多份文件先合并）。

    **口径**：一律按每千项出现次数（‰）归一 —— 两年总量不同，
    直接比绝对数会让所有词都"下跌"。
    """
    from year_compare import compare, load_one

    other: dict = {}
    for p in other_paths:
        one = load_one(p, cfg)
        if other:
            other["n"] += one["n"]
            other["words"].update(one["words"])
            other["discs"].update(one["discs"])
            other["units"].update(one["units"])
        else:
            other = {k: (v.copy() if hasattr(v, "copy") else v)
                     for k, v in one.items()}
    if not other:
        return {}
    return compare({"本年": _to_compare_shape(main_rs), "对比年": other})


def render(data: dict, ins: dict, out: Path, title: str, focus: tuple = (),
           cmp: dict | None = None) -> None:
    def esc(s):
        return html.escape(str(s))

    g0 = data["groups"][0] if data["groups"] else None
    total = data["total"]
    n_files = sum(len(g["files"]) for g in data["groups"])

    # 结论
    concl = "".join(
        f"<div class='c'><div class='ct'>{esc(c['title'])}</div>"
        f"<div class='cx'>{esc(c['text'])}</div>"
        f"<div class='ce'>{esc(c['evidence'])}</div></div>"
        for c in (ins.get("conclusions") or []))

    # 学校排名
    sc = ins.get("school") or {}
    rows_school = "".join(
        f"<tr><td class='n'>{i+1}</td><td>{esc(x['name'])}</td>"
        f"<td class='n'>{x['count']}</td><td class='n'>{x['share']}%</td></tr>"
        for i, x in enumerate((sc.get("top") or [])[:30]))

    # 地域
    rg = ins.get("region") or {}
    # 覆盖率 100% 时不要再写"0 项无法归属" —— 零值说明是废话。
    region_note = (
        f"已识别 {rg.get('coverage', 0)}% 的单位所在地"
        + (f"；{rg.get('unknown', 0)} 项校名不含地名、无法归属。"
           if rg.get("unknown") else "（全部单位均已识别）。")
    ) if rg else ""
    rows_region = "".join(
        f"<tr><td>{esc(x['region'])}</td><td class='n'>{x['count']}</td>"
        f"<td class='n'>{x['share']}%</td></tr>"
        for x in (rg.get("regions") or [])[:20])

    # 研究对象地域
    rr = ins.get("research_regions") or {}
    rows_rr = "".join(
        f"<tr><td>{esc(x['region'])}</td><td class='n'>{x['count']}</td>"
        f"<td class='n'>{x['share']}%</td></tr>"
        for x in (rr.get("regions") or [])[:14])

    # 热点词
    ht = ins.get("hot") or {}
    hot = "".join(f"<span>{esc(x['word'])}<b>{x['count']}</b></span>"
                  for x in (ht.get("top") or [])[:24])

    # 分学科
    dk = ins.get("disc_keywords") or []
    rows_disc = "".join(
        f"<tr><td>{esc(d['discipline'])}</td><td class='n'>{d['count']}</td>"
        f"<td>{' · '.join(esc(k['word']) for k in d['keywords'][:5])}</td>"
        f"<td class='sig'>{' '.join(f'{esc(s[chr(119)+chr(111)+chr(114)+chr(100)])}&times;{s[chr(108)+chr(105)+chr(102)+chr(116)]}' for s in (d.get('signature') or [])[:4])}</td></tr>"
        for d in dk[:15])

    # 政策空白
    pg = ins.get("policy_gap") or {}
    rows_pg = "".join(
        f"<tr><td>{esc(x['name'])}</td><td class='n'>{x['count']}</td>"
        f"<td><span class='lv lv-{esc(x['level'])}'>{esc(x['level'])}</span></td></tr>"
        for x in (pg.get("directions") or []))

    # 对比年（可选）
    cmp_html = ""
    if cmp:
        def _wrows(items):
            return "".join(
                f"<tr><td>{esc(x['word'])}</td><td class='n'>{x['rate_prev']}</td>"
                f"<td class='n'>{x['rate_cur']}</td>"
                f"<td class='n {'up' if x['delta'] > 0 else 'dn'}'>{x['delta']:+d}%</td></tr>"
                for x in items)

        def _drows(items):
            return "".join(
                f"<tr><td>{esc(x['disc'])}</td><td class='n'>{x['n_prev']}</td>"
                f"<td class='n'>{x['n_cur']}</td>"
                f"<td class='n {'up' if x['delta'] > 0 else 'dn'}'>{x['delta']:+.1f}pp</td></tr>"
                for x in items)

        cmp_html = f"""
<h2>与对比年度的变化</h2>
<div class="warn"><b>口径</b>：本年 {cmp['n_first']:,} 项、对比年 {cmp['n_last']:,} 项，
总量相差 {abs(cmp['n_last'] / cmp['n_first'] - 1) * 100:.0f}%。
所以热词对比<strong>一律按每千项出现次数（‰）归一</strong>，不比绝对条数。
学科占比可横向参考，绝对数不可直接相减。<br>
<b>方向</b>：下表是「<b>对比年相对本年</b>」的变化 —— 正值表示对比年更高。</div>

<h2>热词上升最多</h2>
<table><thead><tr><th>词</th><th style="text-align:right">本年 ‰</th>
<th style="text-align:right">对比年 ‰</th><th style="text-align:right">变化</th></tr></thead>
<tbody>{_wrows(cmp['rising'][:14])}</tbody></table>

<h2>热词下降最多</h2>
<table><thead><tr><th>词</th><th style="text-align:right">本年 ‰</th>
<th style="text-align:right">对比年 ‰</th><th style="text-align:right">变化</th></tr></thead>
<tbody>{_wrows(cmp['falling'][:10])}</tbody></table>

<h2>学科占比变化</h2>
<table><thead><tr><th>学科</th><th style="text-align:right">本年</th>
<th style="text-align:right">对比年</th><th style="text-align:right">占比变化</th></tr></thead>
<tbody>{_drows(cmp['discs'][:14])}</tbody></table>
"""

    # 各组构成
    rows_groups = "".join(
        f"<tr><td>{len(g['rs'].rows):,} 条</td><td>{len(g['columns'])} 列</td>"
        f"<td>{'、'.join(esc(c) for c in g['columns'][:6])}</td>"
        f"<td>{'、'.join(f'{esc(s)}({n})' for s, n in g['files'])}</td></tr>"
        for g in data["groups"])

    body = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{esc(title)}</title><style>
:root{{--ink:#1a1a1a;--ink2:#555;--ink3:#888;--line:#e5e2dc;--paper:#faf9f6;--accent:#a8442a}}
*{{box-sizing:border-box}}
body{{margin:0;padding:46px 30px 90px;background:var(--paper);color:var(--ink);
font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;line-height:1.75}}
.wrap{{max-width:1000px;margin:0 auto}}
h1{{font-family:Georgia,"Songti SC",serif;font-size:30px;margin:0 0 6px}}
.sub{{color:var(--ink3);font-size:13px}}
h2{{font-family:Georgia,"Songti SC",serif;font-size:20px;margin:42px 0 6px;
padding-top:20px;border-top:1px solid var(--line)}}
.note{{font-size:12px;color:var(--ink3);margin:0 0 12px}}
table{{width:100%;border-collapse:collapse;font-size:13px;margin-top:8px}}
th{{text-align:left;font-weight:500;color:var(--ink3);font-size:11.5px;
padding:8px;border-bottom:1px solid var(--line)}}
td{{padding:6px 8px;border-bottom:1px solid var(--line);color:var(--ink2);vertical-align:top}}
td.n{{text-align:right;font-variant-numeric:tabular-nums;font-family:Georgia,serif}}
.c{{padding:8px 0;border-bottom:1px dashed var(--line)}}
.ct{{font-size:11.5px;color:var(--accent);letter-spacing:.05em}}
.cx{{font-size:13.5px;line-height:1.8}} .ce{{font-size:11px;color:var(--ink3)}}
.hw span{{display:inline-block;background:#f2efe9;border:1px solid var(--line);
border-radius:2px;padding:3px 8px;margin:3px 5px 3px 0;font-size:12.5px}}
.hw span b{{color:var(--accent);margin-left:5px;font-family:Georgia,serif}}
.sig{{font-size:11.5px;color:var(--ink3)}}
.lv{{font-size:11px;padding:1px 6px;border-radius:2px}}
.lv-空白{{background:rgba(168,68,42,.12);color:var(--accent)}}
.lv-薄弱{{background:rgba(176,138,44,.14);color:#8a6a1f}}
.lv-有布局{{background:rgba(58,107,82,.10);color:#3a6b52}}
.lv-已饱和{{background:var(--line);color:var(--ink3)}}
.up{{color:#a8442a}} .dn{{color:#3a6b52}}
.warn{{background:#fff8f0;border-left:3px solid var(--accent);padding:12px 16px;
font-size:12.5px;color:var(--ink2);margin:10px 0}}
</style></head><body><div class="wrap">
<h1>{esc(title)}</h1>
<div class="sub">{n_files} 份文档合并 · 共 {total:,} 条记录{(' · 仅统计：' + esc('、'.join(focus))) if focus else ''}</div>

<h2>合并了哪些文件</h2>
<p class="note">按列结构分组 —— 列不一样的不能硬并（5 列的表并进 7 列，学科列会全空）。</p>
<table><thead><tr><th>记录数</th><th>列数</th><th>列名</th><th>来源文件（条数）</th></tr></thead>
<tbody>{rows_groups}</tbody></table>

<h2>核心结论</h2>
{concl}

<h2>学校立项数排名</h2>
<p class="note">{esc(sc.get('caliber', ''))}</p>
<table><thead><tr><th>#</th><th>单位</th><th style="text-align:right">立项数</th>
<th style="text-align:right">占比</th></tr></thead><tbody>{rows_school}</tbody></table>

<h2>地域格局（学校在哪）</h2>
<p class="note">{esc(region_note)}</p>
<table><thead><tr><th>省份</th><th style="text-align:right">立项数</th>
<th style="text-align:right">占比</th></tr></thead><tbody>{rows_region}</tbody></table>

<h2>研究对象的地域（研究关注哪）</h2>
<p class="note">{esc(rr.get('note', ''))}</p>
<table><thead><tr><th>区域类型</th><th style="text-align:right">命中</th>
<th style="text-align:right">占比</th></tr></thead><tbody>{rows_rr}</tbody></table>

<h2>研究热点词</h2>
<p class="note">从课题名称提取短语，已剔除通用词与方法词。</p>
<div class="hw">{hot}</div>

<h2>分学科关键词与特色词</h2>
<p class="note">左列是高频词，右列是 lift（本学科比例 ÷ 全体比例）—— 高频词各学科都有，lift 才是学科指纹。</p>
<table><thead><tr><th>学科</th><th style="text-align:right">立项数</th>
<th>高频词</th><th>特色词</th></tr></thead><tbody>{rows_disc}</tbody></table>

<h2>研究空白：政策热、立项少</h2>
<p class="note">{esc(pg.get('note', ''))}</p>
<table><thead><tr><th>方向</th><th style="text-align:right">命中</th><th>判断</th></tr></thead>
<tbody>{rows_pg}</tbody></table>

{cmp_html}
</div></body></html>"""
    out.write_text(body, encoding="utf-8")
    print(f"报告已生成：{out}")


def main() -> int:
    ap = argparse.ArgumentParser(description="多文件合并 → 一份全景报告")
    ap.add_argument("docs", nargs="+", help="要合并的文档路径")
    ap.add_argument("-o", "--out", default="合并报告.html")
    ap.add_argument("-t", "--title", default="")
    ap.add_argument("--focus", default="",
                    help="只统计这些学科，逗号分隔（如 经济学,管理学,统计学）")
    ap.add_argument("--compare", default="",
                    help="对比年度的文件，逗号分隔；给了就多一节「与对比年度的变化」")
    args = ap.parse_args()

    cfg = Config.load()
    print(f"读取 {len(args.docs)} 份文档…")
    focus = tuple(x.strip() for x in args.focus.replace("，", ",").split(",") if x.strip())
    data = merge(args.docs, cfg, focus)
    if not data["groups"]:
        raise SystemExit("没有读到任何表格")
    for g in data["groups"]:
        print(f"  {len(g['rs'].rows):,} 条 × {len(g['columns'])} 列  "
              f"（{len(g['files'])} 份文件）")
    print(f"合计 {data['total']:,} 条")

    main_rs = data["groups"][0]["rs"]
    ins = build_roster_insights(None, [main_rs], cfg=cfg)
    title = args.title or f"{Path(args.docs[0]).stem} 等 {len(args.docs)} 份 · 合并分析"
    if focus:
        title += f"（{'/'.join(focus)} 专项）"
    cmp = {}
    if args.compare.strip():
        others = [x.strip() for x in args.compare.replace("，", ",").split(",") if x.strip()]
        print(f"读取对比年度 {len(others)} 份…")
        cmp = _do_compare(main_rs, others, cfg)
        if cmp:
            print(f"  对比年 {cmp['n_last']:,} 项（本年 {cmp['n_first']:,} 项）")
    render(data, ins, Path(args.out), title, focus, cmp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
