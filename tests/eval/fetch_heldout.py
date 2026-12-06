"""抓取"留出集"(held-out) 文档 —— 本轮 A 方案改动的独立验收材料。

与 fetch_unseen.py 的区别（这是方法论关键）：
- 抓取时**只存原文，不做任何分析、不跑系统、不看抽取结果**；
- 抓完立即写 manifest.json 冻结（URL + 抓取时间 + 体裁 + 内容哈希）；
- 之后**先标 gold（读原文，不看系统输出）**，再改代码，最后才第一次跑评估。
  顺序反了就退化成"照着系统输出编答案"，即又当裁判又当运动员。

用法：
    python tests/eval/fetch_heldout.py            # 抓，默认要 8 份
    python tests/eval/fetch_heldout.py 10         # 指定份数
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
OUT = HERE / "heldout"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "Chrome/120 Safari/537.36",
      "Referer": "https://www.baidu.com/"}

# 站点 -> (列表页, 正文链接正则)。列表页要覆盖不同体裁，避免留出集全是同一类公文。
SITES = [
    ("国家统计局·最新发布", "https://www.stats.gov.cn/sj/zxfb/",
     r'\.?/?\d{6}/t\d{8}_\d+\.html'),
    ("国家统计局·数据解读", "https://www.stats.gov.cn/sj/sjjd/",
     r'\.?/?\d{6}/t\d{8}_\d+\.html'),
    ("国家统计局·统计新闻", "https://www.stats.gov.cn/xw/tjxw/",
     r'\.?/?[a-z]*/?\d{6}/t\d{8}_\d+\.html'),
    ("财政部·财政新闻", "http://www.mof.gov.cn/zhengwuxinxi/caizhengxinwen/",
     r'\.?/?\d{6}/t\d{8}_\d+\.htm'),
    ("教育部·教育要闻", "http://www.moe.gov.cn/jyb_xwfb/",
     r'\.?/?[a-z0-9]+/\d{6}/t\d{8}_\d+\.html'),
    ("中国新闻网", "https://www.chinanews.com.cn/",
     r'//?[a-z]+/\d{4}/\d{2}-\d{2}/\d+\.shtml'),
]

# 涉领导人时政的一律跳过
BLOCK = ("习近平", "总书记", "主席", "总理", "政治局", "李强", "赵乐际",
         "王沪宁", "蔡奇", "丁薛祥", "李希", "常委", "讲话", "出访", "会见")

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


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    want = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 8
    # 第二个参数：只跑名字里含该关键字的站点（用来补体裁，避免留出集被单一来源占满）
    only = sys.argv[2] if len(sys.argv) > 2 else ""

    # 已有语料的标题/URL，避免重复抓（重复 = 又拿已知文档当新证据）
    seen_titles: set[str] = set()
    for d in (HERE / "unseen", HERE / "corpus", OUT):
        if d.exists():
            for f in d.glob("*.md"):
                head = f.read_text(encoding="utf-8", errors="ignore")[:400]
                m = re.search(r"^#\s*(.+)$", head, re.M)
                if m:
                    seen_titles.add(m.group(1).strip()[:24])

    manifest: list[dict] = []
    mpath = OUT / "manifest.json"
    if mpath.exists():
        manifest = json.loads(mpath.read_text(encoding="utf-8"))

    for site_name, listing, pat in SITES:
        if len(manifest) >= want:
            break
        if only and only not in site_name:
            continue
        try:
            page = fetch(listing)
        except Exception as exc:
            print(f"[列表失败] {site_name}: {type(exc).__name__} {exc}")
            continue
        links: list[str] = []
        for a in re.findall(pat, page):
            full = urljoin(listing, a)          # 统计局的列表页给的是相对路径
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
            if len(text) < 800 or nums < 10:
                print(f"  [跳过·正文 {len(text)} 字 / 数值 {nums}] {title[:30]}")
                continue
            name = re.sub(r"\W+", "_", url.rstrip("/").split("/")[-1].split(".")[0])
            if (OUT / f"{name}.md").exists():
                continue
            md = f"# {title}\n\n> 来源：{url}\n\n{text}\n"
            (OUT / f"{name}.md").write_text(md, encoding="utf-8")
            manifest.append({
                "name": name,
                "title": title,
                "site": site_name,
                "url": url,
                "fetched_at": datetime.now().isoformat(timespec="seconds"),
                "chars": len(text),
                "numbers": nums,
                "sha1": hashlib.sha1(text.encode("utf-8")).hexdigest()[:12],
            })
            mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"  [OK] {name:26s} {len(text):6d} 字 数值 {nums:4d}  {title[:30]}")

    print(f"\n留出集共 {len(manifest)} 份 -> {OUT}")
    print("manifest 已冻结于", mpath)
    return 0


if __name__ == "__main__":
    sys.exit(main())
