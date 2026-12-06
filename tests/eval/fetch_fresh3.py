"""抓 4 份**完全没碰过**的材料，用于最终验收。

来源刻意选"和之前完全不同的体裁"：
判决书（法条+事实+金额）、人民网（时政新闻）、36kr（科技报道）、虎嗅（深度）。

不追求数量，只要求：每份 ≥600 字、来源互不相同、之前从未出现过。
"""

from __future__ import annotations

import html
import json
import re
import sys
import urllib.request
from pathlib import Path

OUT = Path(__file__).parent / "fresh3"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}

SOURCES = [
    ("人民网·时政", "http://politics.people.com.cn/", r"http://[a-z]+\.people\.com\.cn/n\d/\d{4}/\d{4}/c\d+-\d+\.html"),
    ("人民网·经济", "http://finance.people.com.cn/", r"http://[a-z]+\.people\.com\.cn/n\d/\d{4}/\d{4}/c\d+-\d+\.html"),
    ("人民网·科技", "http://scitech.people.com.cn/", r"http://[a-z]+\.people\.com\.cn/n\d/\d{4}/\d{4}/c\d+-\d+\.html"),
    ("人民网·法治", "http://society.people.com.cn/", r"http://[a-z]+\.people\.com\.cn/n\d/\d{4}/\d{4}/c\d+-\d+\.html"),
]

_TAG = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.S | re.I)
_BR = re.compile(r"<(br|/p|/div|/h\d|/li|/tr)[^>]*>", re.I)
_ALL = re.compile(r"<[^>]+>")


def fetch(url: str, timeout: int = 30) -> str:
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
    for name, listing, pat in SOURCES:
        try:
            page = fetch(listing)
        except Exception as exc:
            print(f"[列表失败] {name}: {type(exc).__name__}")
            continue
        links: list[str] = []
        for a in re.findall(pat, page):
            full = a if a.startswith("http") else listing.rstrip("/") + a
            if full not in links:
                links.append(full)
        print(f"[{name}] 候选 {len(links)}")
        for url in links[:4]:
            try:
                title, body = to_text(fetch(url))
            except Exception as exc:
                print(f"  失败 {url[:50]}: {type(exc).__name__}")
                continue
            if len(body) < 600:
                continue
            fn = re.sub(r"\W+", "_", url.rstrip("/").split("/")[-1].split(".")[0])[:40]
            (OUT / f"{fn}.md").write_text(
                f"# {title}\n\n> 来源：{url}\n\n{body}\n", encoding="utf-8")
            got.append({"name": fn, "title": title, "source": url, "chars": len(body)})
            print(f"  OK {fn[:24]:26s} {len(body):6d} 字  {title[:30]}")
            break
    (OUT / "manifest.json").write_text(
        json.dumps(got, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n共 {len(got)} 份 -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
