"""抓几份**全新**材料，供现场演示 / 临时测试使用。

和 `fetch_fresh3.py` 的区别：那个是验收用（固定来源、固定体裁）；
这个只要能抓到"当天的新文档"就行，所以来源更多、链接规则更宽松。

输出：`现场测试/` 目录，每份一个 .md，带来源 URL 和抓取时间。

    python tests/fetch_live_docs.py
"""

from __future__ import annotations

import html
import json
import re
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "现场测试"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}

# (标签, 列表页, 文章链接正则, 最多取几篇)
SOURCES = [
    ("人民网·时政", "http://politics.people.com.cn/",
     r"http://[a-z]+\.people\.com\.cn/n\d/\d{4}/\d{4}/c\d+-\d+\.html", 2),
    ("人民网·经济", "http://finance.people.com.cn/",
     r"http://[a-z]+\.people\.com\.cn/n\d/\d{4}/\d{4}/c\d+-\d+\.html", 2),
    ("人民网·科技", "http://scitech.people.com.cn/",
     r"http://[a-z]+\.people\.com\.cn/n\d/\d{4}/\d{4}/c\d+-\d+\.html", 2),
    ("人民网·社会", "http://society.people.com.cn/",
     r"http://[a-z]+\.people\.com\.cn/n\d/\d{4}/\d{4}/c\d+-\d+\.html", 1),
    ("求是网", "http://www.qstheory.cn/",
     r"http://www\.qstheory\.cn/\S+?/c\d+\.htm", 2),
    ("新华网", "http://www.xinhuanet.com/politics/",
     r"http://www\.xinhuanet\.com/\S+?/\d{8}/[0-9a-f]{20,}/c\.html", 2),
]

_TAG = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.S | re.I)
_BR = re.compile(r"<(br|/p|/div|/h\d|/li|/tr)[^>]*>", re.I)
_ALL = re.compile(r"<[^>]+>")


def fetch(url: str, timeout: int = 25) -> str:
    raw = urllib.request.urlopen(
        urllib.request.Request(url, headers=UA), timeout=timeout).read()
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


def to_text(page: str) -> tuple[str, str]:
    m = re.search(r"<title>(.*?)</title>", page, re.S)
    title = html.unescape(m.group(1)).strip() if m else ""
    title = re.split(r"[-_|—]", title)[0].strip()
    body = ""
    for pat in (r'<div[^>]+class="[^"]*(?:article|content|detail|post|text)[^"]*"[^>]*>(.*?)</div>\s*</div>',
                r'<div[^>]+id="[^"]*(?:content|article)[^"]*"[^>]*>(.*?)</div>\s*</div>',
                r"<article[^>]*>(.*?)</article>"):
        m = re.search(pat, page, re.S)
        if m and len(m.group(1)) > 800:
            body = m.group(1)
            break
    if not body:
        body = "".join(re.findall(r"<p[^>]*>.*?</p>", page, re.S))
    body = _TAG.sub("", body)
    body = _BR.sub("\n", body)
    body = html.unescape(_ALL.sub("", body))
    lines = [ln.strip() for ln in body.split("\n")]
    return title, "\n\n".join(ln for ln in lines if len(ln) > 2)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    got: list[dict] = []
    seen: set[str] = set()
    for name, listing, pat, want in SOURCES:
        try:
            page = fetch(listing)
        except Exception as exc:
            print(f"[列表失败] {name}: {type(exc).__name__}")
            continue
        links: list[str] = []
        for a in re.findall(pat, page):
            if a not in links:
                links.append(a)
        print(f"[{name}] 候选 {len(links)}")
        n = 0
        for url in links[:8]:
            if n >= want or url in seen:
                continue
            try:
                title, body = to_text(fetch(url))
            except Exception as exc:
                print(f"  跳过 {url[:46]}: {type(exc).__name__}")
                continue
            if len(body) < 800 or not re.search(r"[\u4e00-\u9fa5]{4}", title):
                continue
            seen.add(url)
            fn = re.sub(r"[^\w\u4e00-\u9fa5]+", "_", title)[:32].strip("_")
            (OUT / f"{fn}.md").write_text(
                f"# {title}\n\n> 来源：{url}\n> 抓取：{datetime.now():%Y-%m-%d %H:%M}\n\n{body}\n",
                encoding="utf-8")
            got.append({"name": fn, "title": title, "source": url,
                        "kind": name, "chars": len(body)})
            print(f"  OK {fn[:22]:24s} {len(body):6d} 字  {title[:30]}")
            n += 1
    (OUT / "manifest.json").write_text(
        json.dumps(got, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n共 {len(got)} 份 -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
