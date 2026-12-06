"""抓取**第三批**全新语料（fresh set）——用于检验 C3 堆叠 / B 残差 / A1 增速三项改动的泛化性。

与前两批的区别（这点决定测试有没有意义）：
- 换站点、换体裁，避开"高校立项""敦煌""辟谣报道/时政分析"这些系统已见过的领域；
- 排除 corpus / unseen / heldout 里已出现过的标题——拿见过的文档当新证据等于自己骗自己；
- 抓取阶段**只存原文，不跑系统、不看抽取结果**，manifest 冻结后第一次跑分析。

用法：
    python tests/eval/fetch_fresh.py 6
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / "fresh"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "Chrome/120 Safari/537.36",
      "Referer": "https://www.baidu.com/"}

# 站点 -> (列表页, 正文链接正则)。刻意与前两批来源不同，且偏好"有数字的产业/民生/科普"类。
SITES = [
    ("中国新闻网·财经", "https://www.chinanews.com.cn/cj/",
     r'(//[a-z]+/\d{4}/\d{2}-\d{2}/\d+\.shtml)'),
    ("中国新闻网·科技", "https://www.chinanews.com.cn/kj/",
     r'(//[a-z]+/\d{4}/\d{2}-\d{2}/\d+\.shtml)'),
    ("中国新闻网·生活", "https://www.chinanews.com.cn/sh/",
     r'(//[a-z]+/\d{4}/\d{2}-\d{2}/\d+\.shtml)'),
    ("中国新闻网·社会", "https://www.chinanews.com.cn/sh/",
     r'(//[a-z]+/\d{4}/\d{2}-\d{2}/\d+\.shtml)'),
    ("中国新闻网·国际", "https://www.chinanews.com.cn/gj/",
     r'(//[a-z]+/\d{4}/\d{2}-\d{2}/\d+\.shtml)'),
    ("国家统计局·数据解读", "https://www.stats.gov.cn/sj/sjjd/",
     r'href="([^"]*?/\d{6}/t\d{8}_\d+\.html)"'),
]

# 涉领导人政的、纯会议纪要的，一律跳过
BLOCK = ("习近平", "总书记", "主席", "总理", "政治局", "李强", "赵乐际",
         "王沪宁", "蔡奇", "丁薛祥", "李希", "常委", "出访", "会见", "贺电",
         "座谈会", "学习贯彻", "重要讲话")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from docviz.nlp.units import NUM_RE as _NUM  # noqa: E402

urljoin = urllib.parse.urljoin
_TAG = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.S | re.I)
_BR = re.compile(r"<(br|/p|/div|/h\d)[^>]*>", re.I)
_ALL = re.compile(r"<[^>]+>")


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
    return [ln.strip() for ln in frag.split("\n") if ln.strip()]


def to_text(page: str) -> tuple[str, str]:
    m = re.search(r"<title>(.*?)</title>", page, re.S)
    title = ""
    if m:
        title = html.unescape(m.group(1)).strip()
        title = re.split(r"[-_|—]+", title)[0].strip()
    m = re.search(r'<div[^>]+(?:id|class)="[^"]*(?:content|TRS_Editor|article|pages_content)[^"]*"[^>]*>(.*?)</div>\s*(?:</div>|</body>)',
                  page, re.S)
    cand_a = "\n\n".join(_clean(m.group(1))) if m else ""
    cand_b = "\n\n".join(_clean("".join(re.findall(r"<p[^>]*>.*?</p>", page, re.S))))
    body = cand_a if len(cand_a) >= len(cand_b) else cand_b
    if not body:
        body = "\n\n".join(_clean(page))
    return title, body


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    want = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 6

    seen_titles: set[str] = set()
    for d in (HERE / "unseen", HERE / "corpus", HERE / "heldout", OUT):
        if d.exists():
            for f in d.glob("*.md"):
                m = re.search(r"^#\s*(.+)$", f.read_text(encoding="utf-8", errors="ignore")[:400], re.M)
                if m:
                    seen_titles.add(m.group(1).strip()[:24])

    manifest: list[dict] = []
    mpath = OUT / "manifest.json"
    if mpath.exists():
        manifest = json.loads(mpath.read_text(encoding="utf-8"))

    for site_name, listing, pat in SITES:
        if len(manifest) >= want:
            break
        try:
            page = fetch(listing)
        except Exception as exc:
            print(f"[列表失败] {site_name}: {type(exc).__name__} {exc}")
            continue
        links: list[str] = []
        for a in re.findall(pat, page):
            full = urljoin(listing, a)
            if full not in links:
                links.append(full)
        print(f"[{site_name}] 候选 {len(links)} 条")

        for url in links[:40]:
            if len(manifest) >= want:
                break
            if any(m["url"] == url for m in manifest):
                continue
            try:
                title, text = to_text(fetch(url))
            except Exception as exc:
                print(f"  [失败] {url}: {type(exc).__name__}")
                continue
            if not title or any(b in title for b in BLOCK):
                print(f"  [跳过·涉时政] {title[:30]}")
                continue
            if title[:24] in seen_titles:
                print(f"  [跳过·与已有语料重复] {title[:30]}")
                continue
            nums = len(_NUM.findall(text))
            if len(text) < 900 or nums < 10:
                print(f"  [跳过·正文 {len(text)} 字 / 数值 {nums}] {title[:30]}")
                continue
            name = re.sub(r"\W+", "_", url.rstrip("/").split("/")[-1].split(".")[0])[:40]
            if (OUT / f"{name}.md").exists():
                continue
            (OUT / f"{name}.md").write_text(f"# {title}\n\n> 来源：{url}\n\n{text}\n", encoding="utf-8")
            manifest.append({
                "name": name, "title": title, "site": site_name, "url": url,
                "fetched_at": datetime.now().isoformat(timespec="seconds"),
                "chars": len(text), "numbers": nums,
                "sha1": hashlib.sha1(text.encode("utf-8")).hexdigest()[:12],
            })
            mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"  [OK] {name:26s} {len(text):6d} 字 数值 {nums:4d}  {title[:34]}")

    print(f"\n新语料共 {len(manifest)} 份 -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())