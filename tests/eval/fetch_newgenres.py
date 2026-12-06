"""抓取**全新来源 + 全新体裁**的文档（fresh2）—— 用于发现新问题，不用于调参。

为什么还要再抓一批：

`heldout/`（21 份）和 `fresh/`（13 份）**全部来自两个来源** ——
国家统计局、中国新闻网。体裁高度同质（统计公报 / 新闻通稿 / 政策解读），
所以那批文档上的 0.90+ 召回说明不了泛化性。项目记忆里已记过这条。

本批刻意换两个**结构完全不同**的来源：

| 来源 | 体裁 | 与已有语料的结构差异 |
|---|---|---|
| 巨潮资讯（PDF） | 上市公司半年报 / 业绩预告 / 业绩快报 | 超长（1300KB）、海量财务表格、区间值 `1.2 亿~1.5 亿`、`-` 表示空值 |
| 新浪体育（HTML） | 赛事报道 | 比分 `112-105`、音译球员名、球队名、技术统计 |

同时这也是第一次系统性走 **PDF 路径**（此前只有单点验证）。

纪律（与 heldout 一致，但目的不同）：
* 抓取阶段**只存原文**，不跑系统、不看抽取结果；
* 这批**不标 gold、不打分** —— 它的产出是"修复清单"，不是准确率；
* 因此它可以被反复读、反复改规则，不像 heldout 一碰就脏。

用法：
    python tests/eval/fetch_newgenres.py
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
OUT = HERE / "fresh2"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

# 巨潮：已确认可用的公告（代码, 简称, 体裁, PDF 相对路径）
CNINFO = [
    ("300937", "药易购", "上市公司半年报（超长·财务表格）",
     "finalpage/2026-10-23/1225621581.PDF"),
    ("688033", "天宜上佳", "业绩预告（区间值）",
     "finalpage/2026-10-24/1225620290.PDF"),
    ("300107", "建新股份", "业绩快报（表格为主）",
     "finalpage/2026-10-21/1225614512.PDF"),
]

SINA_CATS = [
    ("https://sports.sina.com.cn/nba/", "NBA 赛事报道"),
    ("https://sports.sina.com.cn/csl/", "中超赛事报道"),
]

_ART = re.compile(r'<div[^>]+id="artibody"[^>]*>(.*?)</div>\s*<!--', re.S)
_TAG = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.S | re.I)
_BR = re.compile(r"<(br|/p|/div|/h\d|/li)[^>]*>", re.I)
_ALL = re.compile(r"<[^>]+>")


def fetch(url: str, timeout: int = 60) -> bytes:
    return urllib.request.urlopen(
        urllib.request.Request(url, headers=UA), timeout=timeout).read()


def _decode(raw: bytes) -> str:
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
    return [ln.strip() for ln in frag.split("\n") if ln.strip()]


def _write(name: str, title: str, source: str, body: str,
           manifest: list[dict], extra: dict) -> None:
    (OUT / f"{name}.md").write_text(
        f"# {title}\n\n> 来源：{source}\n\n{body}\n", encoding="utf-8")
    rec = {
        "name": name,
        "title": title,
        "source": source,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "chars": len(body),
        "sha1": hashlib.sha1(body.encode("utf-8")).hexdigest()[:12],
        **extra,
    }
    manifest.append(rec)
    print(f"  [OK] {name:22s} {len(body):7d} 字  {title[:36]}")


def grab_pdf(manifest: list[dict]) -> None:
    from docviz.config import Config
    from docviz.extractors import extract_file

    cfg = Config.load()
    for code, sec, genre, rel in CNINFO:
        url = f"http://static.cninfo.com.cn/{rel}"
        name = f"pdf_{code}"
        pdf = OUT / f"{name}.pdf"
        if not pdf.exists():
            try:
                pdf.write_bytes(fetch(url, timeout=180))
            except Exception as exc:
                print(f"  [下载失败] {sec}: {type(exc).__name__} {exc}")
                continue
        try:
            m = extract_file(str(pdf), cfg)
            body = m.text()
        except Exception as exc:
            print(f"  [解析失败] {sec}: {type(exc).__name__} {exc}")
            continue
        title = getattr(m, "title", "") or f"{sec} {genre}"
        _write(name, title, url, body, manifest,
               {"genre": genre, "kind": "pdf", "sec": sec})


# 彩票类一律跳过：`/l/` 是新浪的彩票频道，标题也常出现这些词。
# 第一版只挡了"彩票"两个字，结果抓到 4 篇全是双色球（标题里写的是"双色球"）。
_LOTTERY = ("彩票", "双色球", "大乐透", "福彩", "体彩", "排列三", "排列五",
            "竞彩", "奖池", "开奖", "头奖", "蓝球", "红球")


def grab_sina(manifest: list[dict]) -> None:
    seen: set[str] = set()
    for listing, genre in SINA_CATS:
        try:
            page = _decode(fetch(listing))
        except Exception as exc:
            print(f"  [列表失败] {listing}: {type(exc).__name__}")
            continue
        links: list[str] = []
        for a in re.findall(
                r"https?://sports\.sina\.com\.cn/[a-z]+/[0-9-]+/doc-[a-z0-9]+\.shtml", page):
            # `/l/` 是彩票频道，整段跳过
            if re.search(r"sports\.sina\.com\.cn/l/", a):
                continue
            if a not in links:
                links.append(a)
        got = 0
        for url in links:
            if got >= 2:
                break
            if url in seen:
                continue
            seen.add(url)
            try:
                page2 = _decode(fetch(url))
            except Exception:
                continue
            mt = re.search(r"<title>(.*?)</title>", page2, re.S)
            title = html.unescape(mt.group(1)).strip() if mt else ""
            title = re.split(r"[|_]", title)[0].strip()
            if any(k in title for k in _LOTTERY):
                continue
            m = _ART.search(page2)
            body = "\n\n".join(_clean(m.group(1))) if m else ""
            if len(body) < 500:
                continue
            name = "sina_" + re.sub(r"\W+", "_", url.rstrip("/").split("/")[-1])[:20]
            _write(name, title, url, body, manifest,
                   {"genre": genre, "kind": "html"})
            got += 1


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    manifest: list[dict] = []
    print("[1] 巨潮资讯 PDF")
    grab_pdf(manifest)
    print("[2] 新浪体育")
    grab_sina(manifest)
    (OUT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nfresh2 共 {len(manifest)} 份 -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
