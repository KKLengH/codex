"""第四批留出集：**全新体裁盲测**（2026-10-24）。

前三批都集中在"政府统计 / 政策 / 说明书"这几类，系统被反复看过、改过。
这一批换四种系统完全没见过的版式，用来回答一个问题：

    当前这套「LLM 主导 + 本地校验」的架构，在没调过参的新体裁上还站得住吗？

四类目标：
  ① 招投标公告   —— 金额、期限、数量密集，但写法是"条款体"不是"数据体"
  ② 干部任前公示 —— 真实简历型：姓名/民族/出生年月/学历/现任职务/拟任职务
  ③ 机关食堂菜单 —— 名称+价格，还有"0.5元区 / 6元区"这种**分组标签**结构
  ④ 公租房申请公示 —— 表单型：序号/关系/姓名/家庭人口/社区，典型多列小表

抓取纪律（沿用前几批踩过的坑）：
  * 只认"够长或带句号"的段落，**不能用冒号判导航**（`当前位置： 首页 >` 也带冒号）；
  * 表格必须转成 Markdown 表格落盘，否则竖排还原和表格通道都失效；
  * 抓不到正文就整份丢弃，不拿导航凑数。

用法：
    python tests/eval/fetch_heldout4.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import httpx
from lxml import html as LH

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "heldout4"

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
      "Accept-Language": "zh-CN,zh;q=0.9"}

# (文件名, 体裁标签, 来源, URL, 正文选择器候选)
TARGETS = [
    ("bid_tender", "招标公告", "中国政府采购网",
     "http://www.ccgp.gov.cn/cggg/dfgg/gkzb/202610/t20261024_27557816.htm",
     ["//div[contains(@class,'vF_detail_content')]", "//div[@id='content']"]),
    ("resume_cadre", "干部任前公示（简历型）", "人民网·组织人事",
     "http://renshi.people.com.cn/n1/2026/0116/c139617-40646550.html",
     ["//div[contains(@class,'rm_txt_con')]", "//div[@id='rwb_zw']",
      "//div[contains(@class,'content')]"]),
    ("menu_canteen", "机关食堂菜单", "宣城市机关事务管理局",
     "https://mp.weixin.qq.com/s?__biz=MzU0NDE2NTE2Mw==&mid=2247547742&idx=3"
     "&sn=a54e5ba479117fc4a9001e24f887d5f6&chksm=fa67e0188d4d7a407421412c2b01530e7dabc3937661c31e2e23b92afe54209745c14279c90d&scene=27",
     ["//div[@id='js_content']"]),
    ("form_housing", "保障房申请公示（表单型）", "龙泉市人民政府",
     "https://www.longquan.gov.cn/col/col1229426703/art/2026/"
     "art_f45d833af671406f860ccc453426a64b.html",
     ["//div[contains(@class,'article')]", "//div[contains(@class,'content')]",
      "//div[contains(@class,'zoom')]", "//div[contains(@class,'TRS_Editor')]"]),
]

_BAD_TAGS = {"script", "style", "noscript", "iframe", "svg"}


def fetch(url: str) -> str:
    with httpx.Client(timeout=30, follow_redirects=True, headers=UA) as c:
        r = c.get(url)
        r.raise_for_status()
        # 微信/部分政府站是 utf-8，人民网可能是 gbk；httpx 会按 header 猜，猜错时兜底
        if r.encoding in (None, "ascii"):
            r.encoding = "utf-8"
        return r.text


def table_to_md(tbl) -> str:
    """把 <table> 转成 **一整块** Markdown 表格（内部单换行）。

    三个必须踩对的点：

    1. 表格行之间**不能有空行** —— Markdown 表格要求表头、分隔行、数据行紧挨着。
       第一版把每行当独立段落输出、join 时插了空行，结果整张表没被识别成表格，
       `model.tables` 是空的，记录集直接为 []（保障房公示那份就是这么丢的）。
    2. 单元格里的 `*` 要转义 —— 身份证脱敏号 `420321********3541` 里的 `**`
       会被当成粗体标记吃掉，抓下来变成 `4203213541`，数据当场损坏。
    3. **必须按 rowspan/colspan 建网格** —— 保障房公示里「申请家庭人口」和
       「户籍所在社区」两列是 `rowspan="3"`，后续两行只有 3 个 `<td>`。
       不做网格追踪就会把「丈夫」塞进「序号」列、「胡永彬」塞进「与申请人关系」列，
       **整张表左移一格**。这种错位比丢数据更危险：每个数都挂着错的列名，
       画成图完全看不出异常。
    """
    grid: dict[tuple[int, int], str] = {}
    taken: set[tuple[int, int]] = set()      # 被 rowspan/colspan 占住的格子
    ncol = 0
    for r, tr in enumerate(tbl.xpath(".//tr")):
        c = 0
        for cell in tr.xpath("./td|./th"):
            while (r, c) in taken:
                c += 1
            try:
                rs = max(1, int(cell.get("rowspan") or 1))
                cs = max(1, int(cell.get("colspan") or 1))
            except (TypeError, ValueError):
                rs, cs = 1, 1
            rs, cs = min(rs, 40), min(cs, 20)     # 防脏数据把网格撑爆
            txt = " ".join("".join(cell.itertext()).split()).replace("*", "\\*")
            grid[(r, c)] = txt
            for dr in range(rs):
                for dc in range(cs):
                    if dr or dc:
                        taken.add((r + dr, c + dc))
                        grid[(r + dr, c + dc)] = ""
            ncol = max(ncol, c + cs)
            c += cs
    nrow = max((k[0] for k in grid), default=-1) + 1
    if nrow < 2 or ncol < 2:
        return ""
    rows = [[grid.get((r, c), "") for c in range(ncol)] for r in range(nrow)]
    rows = [r for r in rows if any(x for x in r)]
    if len(rows) < 2:
        return ""
    out = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * ncol]
    for r in rows[1:]:
        out.append("| " + " | ".join(r) + " |")
    return "\n".join(out)


def walk(el, out: list[str]) -> None:
    """按文档顺序输出文本与表格，表格不重复取内部单元格文本。"""
    for ch in el:
        tag = ch.tag if isinstance(ch.tag, str) else ""
        if tag.lower() in _BAD_TAGS:
            continue
        if tag.lower() == "table":
            block = table_to_md(ch)
            if block:
                out.append(block)      # 整块加入，join 时不会被插空行
            continue
        if ch.text and ch.text.strip():
            out.append(ch.text.strip())
        walk(ch, out)
        if ch.tail and ch.tail.strip():
            out.append(ch.tail.strip())


def _bodyish(s: str) -> bool:
    # 只认"够长"或"带句号"。**不能用冒号** —— `当前位置： 首页 >` 也带冒号。
    return len(s) >= 20 or "。" in s


def _trim_nav(lines: list[str]) -> list[str]:
    i, j = 0, len(lines) - 1
    while i <= j and not _bodyish(lines[i]):
        i += 1
    while j >= i and not _bodyish(lines[j]):
        j -= 1
    return lines[i:j + 1] if i <= j else lines


def extract(page: str, sels: list[str]) -> str:
    doc = LH.fromstring(page)
    for bad in doc.xpath("//script|//style|//noscript"):
        bad.getparent().remove(bad)
    node = None
    for s in sels:
        found = doc.xpath(s)
        if found:
            node = found[0]
            break
    if node is None:
        # 兜底：取"文本量最大的 div"，通常就是正文容器
        best, best_n = None, 0
        for d in doc.xpath("//div|//article|//section"):
            n = len("".join(d.itertext()))
            if n > best_n:
                best, best_n = d, n
        node = best if best is not None else doc
    raw: list[str] = []
    if node.text and node.text.strip():
        raw.append(node.text.strip())
    walk(node, raw)
    lines: list[str] = []
    for s in raw:
        s = re.sub(r"[\u3000\xa0]+", " ", s).strip()
        if s and s not in lines[-1:]:
            lines.append(s)
    return "\n\n".join(_trim_nav(lines))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = []
    for name, genre, source, url, sels in TARGETS:
        try:
            page = fetch(url)
            text = extract(page, sels)
        except Exception as exc:
            print(f"  [失败] {name}: {type(exc).__name__} {exc}")
            continue
        if len(text) < 800:
            print(f"  [丢弃] {name}: 正文只有 {len(text)} 字，疑似抓到导航")
            continue
        nums = len(re.findall(r"\d", text))
        md = (f"# {genre}\n\n"
              f"> 来源：{url}\n> 体裁：{genre}\n\n{text}\n")
        (OUT / f"{name}.md").write_text(md, encoding="utf-8")
        manifest.append({"name": name, "genre": genre, "source": source,
                         "url": url, "chars": len(text), "digits": nums})
        print(f"  [OK] {name}: {len(text)} 字 / {nums} 个数字")

    (OUT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n共 {len(manifest)} 份 → {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
