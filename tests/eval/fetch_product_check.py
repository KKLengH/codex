"""产品验证用材料：抓几份**不同体裁的真实文档**，然后用真实用户的眼光读报告。

与 `fetch_newgenres.py` 的区别：那批是"新来源新体裁"（PDF 财报 + 体育评论），
目的是找**提取层**的问题；这一批是"不同**用途**的文档"
（政策通知 / 统计公告 / 处罚决定 / 长政策文件），
目的是回答一个产品问题：

    **这份报告读完之后，用户知道这份文档说了什么吗？**

所以这批材料**不追求数量，追求体裁差异**：条款式的、数据式的、
叙事式的各来一份。抓完直接跑报告，人眼读。

用法：
    python tests/eval/fetch_product_check.py
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / "product"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
      "Referer": "https://www.baidu.com/"}

# 列表页 + 正文链接正则 + 体裁标签
SITES = [
    # 财政部的列表页给的是相对路径 `./202610/t20261026_4003460.htm`，
    # 正则要按相对路径写，再用 urljoin 补全。
    ("财政部·政务公告", "http://zwgls.mof.gov.cn/ywgg/",
     r"\./\d{6}/t\d{8}_\d+\.htm", "政策通知（条款+数字）"),
    ("财政部·统计数据", "http://gks.mof.gov.cn/tongjishuju/",
     r"\./\d{6}/t\d{8}_\d+\.htm", "统计公告（数据密集）"),
    ("财政部·税政司", "http://szs.mof.gov.cn/zhengcefabu/",
     r"\./\d{6}/t\d{8}_\d+\.htm", "政策文件（长文·多章）"),
]

_TAG = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.S | re.I)
_BR = re.compile(r"<(br|/p|/div|/h\d|/li|/tr)[^>]*>", re.I)
_ALL = re.compile(r"<[^>]+>")


def fetch(url: str, timeout: int = 40) -> str:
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
    for pat in (
        r'<div[^>]+class="[^"]*(?:TRS_Editor|pages_content|content|detail)[^"]*"[^>]*>(.*?)</div>\s*(?:</div>|</body>)',
        r'<div[^>]+id="[^"]*(?:content|zoom)[^"]*"[^>]*>(.*?)</div>\s*(?:</div>|</body>)',
    ):
        m = re.search(pat, page, re.S)
        if m:
            body = m.group(1)
            break
    if not body:
        body = "".join(re.findall(r"<p[^>]*>.*?</p>", page, re.S))
    body = _TAG.sub("", body)
    body = _BR.sub("\n", body)
    body = html.unescape(_ALL.sub("", body))
    lines = [ln.strip() for ln in body.split("\n")]
    return title, "\n\n".join(ln for ln in lines if ln and not re.fullmatch(r"[　\s]*", ln))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    manifest: list[dict] = []
    for site, listing, pat, genre in SITES:
        try:
            page = fetch(listing)
        except Exception as exc:
            print(f"[列表失败] {site}: {type(exc).__name__} {exc}")
            continue
        links: list[str] = []
        for a in re.findall(pat, page):
            full = a if a.startswith("http") else site_url(listing, a)
            if full not in links:
                links.append(full)
        print(f"[{site}] 候选 {len(links)} 条")
        got = 0
        for url in links:
            if got >= 3:
                break
            try:
                title, body = to_text(fetch(url))
            except Exception as exc:
                print(f"  [失败] {url}: {type(exc).__name__}")
                continue
            if len(body) < 400:
                continue
            name = re.sub(r"\W+", "_", url.rstrip("/").split("/")[-1].split(".")[0])
            (OUT / f"{name}.md").write_text(
                f"# {title}\n\n> 来源：{url}\n\n{body}\n", encoding="utf-8")
            manifest.append({
                "name": name, "title": title, "genre": genre, "source": url,
                "chars": len(body),
                "fetched_at": datetime.now().isoformat(timespec="seconds"),
                "sha1": hashlib.sha1(body.encode("utf-8")).hexdigest()[:12],
            })
            print(f"  [OK] {name:22s} {len(body):6d} 字  {genre}  {title[:28]}")
            got += 1
    (OUT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n共 {len(manifest)} 份 -> {OUT}")
    return 0


def site_url(listing: str, rel: str) -> str:
    from urllib.parse import urljoin
    return urljoin(listing, rel)


if __name__ == "__main__":
    sys.exit(main())
