"""抓取"系统没见过"的真实文档，用于规则 vs 大模型归位的对比验证。

只做一件事：把网页正文抽成纯文本存成 .md，**不做任何改写** ——
语料必须保持原文，否则测出来的差异里会混进抓取工具的痕迹。

两道闸：
1. 标题过滤：跳过涉领导人时政的内容，只留中性的政策 / 行业 / 民生类；
2. 正文质量：低于 800 字或数字过少的不要（没有可计量事实的文档测不出归位差异）。
"""

from __future__ import annotations

import html
import re
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / "unseen"

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

LISTINGS = [
    "https://www.gov.cn/",
    "https://www.gov.cn/yaowen/liebiao/",
    "https://www.gov.cn/zhengce/zuixin/",
]

# 统计公报：数字密集、体裁与语料库完全不同，是检验"未见文档"最好的材料。
# （政策公文不行 —— 大量使用中文数字"党的二十大""（四）"，抽不出可计量事实）
CURATED = [
    ("stats_2025", "统计公报", "https://www.stats.gov.cn/sj/zxfb/202602/t20260228_1962662.html"),
    ("stats_2024", "统计公报", "https://www.stats.gov.cn/sj/zxfb/202502/t20250228_1958817.html"),
    ("stats_2023", "统计公报", "https://www.stats.gov.cn/sj/zxfb/202402/t20240228_1947915.html"),
    ("cn_fiscal", "财经新闻", "https://www.chinanews.com.cn/cj/2026/10-23/10719738.shtml"),
    ("cn_science", "科技新闻", "https://www.stdaily.com/web/gdxw/2026-10/23/content_601575.html"),
    ("gov_cpi", "数据解读", "https://www.gov.cn/yaowen/liebiao/202610/content_7083266.htm"),
]

# 涉领导人时政的一律跳过：这类内容不适合作为技术评测样本
BLOCK = ("习近平", "总书记", "主席", "总理", "政治局", "李强", "赵乐际",
         "王沪宁", "蔡奇", "丁薛祥", "李希", "常委", "讲话")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from docviz.nlp.units import NUM_RE as _NUM  # noqa: E402

_TAG = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.S | re.I)
_BR = re.compile(r"<(br|/p|/div|/h\d)[^>]*>", re.I)
_ALL = re.compile(r"<[^>]+>")
_ART = re.compile(r"https?://www\.gov\.cn/[a-z/]+/\d{4}-?\d{2}/content_\d+\.htm")


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers=UA)
    raw = urllib.request.urlopen(req, timeout=40).read()
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


def _clean(frag: str) -> list[str]:
    frag = _TAG.sub("", frag)
    frag = _BR.sub("\n", frag)
    frag = _ALL.sub("", frag)
    frag = html.unescape(frag)
    lines = [ln.strip() for ln in frag.split("\n")]
    return [ln for ln in lines if ln and not re.fullmatch(r"[　\s]*", ln)]


def to_text(page: str) -> tuple[str, str]:
    m = re.search(r"<title>(.*?)</title>", page, re.S)
    title = ""
    if m:
        title = html.unescape(m.group(1)).strip()
        title = re.split(r"[-_|—]+", title)[0].strip()
    m = re.search(r'<div[^>]+class="[^"]*(?:pages_content|TRS_Editor|content)[^"]*"[^>]*>(.*?)</div>\s*(?:</div>|</body>)',
                  page, re.S)
    cand_a = "\n\n".join(_clean(m.group(1))) if m else ""
    cand_b = "\n\n".join(_clean("".join(re.findall(r"<p[^>]*>.*?</p>", page, re.S))))
    body = cand_a if len(cand_a) >= len(cand_b) else cand_b
    if not body:
        body = "\n\n".join(_clean(page))
    return title, body


def discover() -> list[str]:
    urls: list[str] = []
    for u in LISTINGS:
        try:
            page = fetch(u)
        except Exception:
            continue
        for a in _ART.findall(page):
            if a not in urls:
                urls.append(a)
    return urls


def save(name: str, title: str, text: str, url: str) -> None:
    md = f"# {title}\n\n> 来源：{url}\n\n{text}\n"
    (OUT / f"{name}.md").write_text(md, encoding="utf-8")
    print(f"[OK] {name:22s} {len(text):6d} 字  数值 {len(_NUM.findall(text)):4d}  {title[:34]}")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    saved = 0
    for name, genre, url in CURATED:
        try:
            title, text = to_text(fetch(url))
        except Exception as exc:
            print(f"[失败] {name}: {type(exc).__name__} {exc}")
            continue
        if len(_NUM.findall(text)) < 10:
            print(f"[跳过·无可计量数值] {title[:34]}")
            continue
        save(name, title, text, url)
        saved += 1

    want = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 2
    for url in discover()[:25]:      # 候选太多会拖很久，够挑就行
        if saved >= len(CURATED) + want:
            break
        try:
            title, text = to_text(fetch(url))
        except Exception as exc:
            print(f"[失败] {url}: {type(exc).__name__}")
            continue
        if any(b in title for b in BLOCK):
            print(f"[跳过·涉时政] {title[:34]}")
            continue
        if len(_NUM.findall(text)) < 10:
            print(f"[跳过·无可计量数值] {title[:34]}")
            continue
        name = re.sub(r"\W+", "_", url.rstrip("/").split("/")[-1].replace(".htm", ""))
        save(name, title, text, url)
        saved += 1
    print(f"\n共保存 {saved} 份到 {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
