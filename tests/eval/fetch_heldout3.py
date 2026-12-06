"""抓取第三批留出集：**体裁**留出集（不是来源留出集）。

前两批留出集的来源只有两个 —— 国家统计局（14 份统计公报）、中国新闻网（7 份新闻）。
体裁高度同质：全是"有数字的公文/新闻稿"。而 corpus 那 18 份是我们自己合成的，
能测忠实性，测不了泛化性。

这一批专门补**体裁**：政策文件 / 法律法规 / 上市公司财报 / 产品技术规格 /
药品说明书 / 科研项目指南。每份都先存原文、写 manifest 冻结，
**抓完不分析、不跑系统**，标注 gold 时只读原文。

用法：
    python tests/eval/fetch_heldout3.py            # 抓清单里的全部
    python tests/eval/fetch_heldout3.py --list     # 只看清单不抓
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

HERE = Path(__file__).resolve().parent
OUT = HERE / "heldout3"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120 Safari/537.36",
      "Referer": "https://www.baidu.com/",
      "Accept-Language": "zh-CN,zh;q=0.9"}

# (文件名, 体裁, 站点, URL)
# 体裁要尽量互不重叠 —— 这是这批材料的唯一意义。
TARGETS = [
    ("policy_residence", "政策文件",
     "中国政府网", "https://www.gov.cn/zhengce/content/202605/content_7069960.htm"),
    ("policy_carbon", "政策文件·指标型",
     "海南省税务局", "https://hainan.chinatax.gov.cn/ssxc_1_4/09165938.html"),
    ("financial_semi_annual", "上市公司财报摘要",
     "上海证券报", "https://paper.cnstock.com/html/2026-08/28/content_2261463.htm"),
    ("law_procedure", "行政法规",
     "国务院公报", "https://www.gov.cn/gongbao/2026/issue_12766/202605/content_7070603.html"),
    ("manual_drone_spec", "产品技术规格",
     "大疆行业应用", "https://enterprise.dji.com/cn/mavic-3-enterprise/specs"),
    ("manual_drug", "药品说明书",
     "39健康", "https://wapypk.39.net/508449/manual/"),
    ("academic_nsfc", "科研项目指南",
     "国家自然科学基金委", "https://www.nsfc.gov.cn/p1/3381/2824/99667.html"),
    # 中文期刊全文（知网/万方）需要登录，抓不到；中科院科研进展是开放可达的、
    # 带研究数据的科技报道，作为"学术生态"的第二份材料，但它不是论文本身。
    ("academic_cas_progress", "科研进展报道",
     "中国科学院", "https://www.cas.cn/syky/202610/t20261022_5122670.shtml"),
]

_TAG = re.compile(r"<(script|style|noscript)[^>]*>.*?</\1>", re.S | re.I)
_BR = re.compile(r"<(br|/p|/div|/h\d|/li|/tr)[^>]*>", re.I)
_ALL = re.compile(r"<[^>]+>")
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.S | re.I)


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers=UA)
    raw = urllib.request.urlopen(req, timeout=45).read()
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


def _lines(frag: str) -> list[str]:
    frag = _TAG.sub("", frag)
    frag = _BR.sub("\n", frag)
    frag = _ALL.sub("", frag)
    frag = html.unescape(frag).replace("\u00a0", " ").replace("\u3000", " ")
    out = []
    for ln in frag.split("\n"):
        ln = re.sub(r"[ \t]+", " ", ln).strip()
        if ln and not re.fullmatch(r"[\s|·•\-—_=]+", ln):
            out.append(ln)
    return out


def _trim_nav(lines: list[str]) -> list[str]:
    """削掉正文前后的导航/页脚块。

    真实网页抓下来的正文前面永远挂着一串导航（`首页`/`简`/`繁`/`当前位置：`），
    后面跟着版权声明和"责任编辑"。它们不影响抽取正确性，但会污染词频、
    实体和章节识别 —— 更麻烦的是会进 gold 的"关键事实"候选，让人误标。

    判据只看长度：导航行都很短（≤ 12 字）且不含句读。从两端往中间收，
    遇到第一行"像正文"的就停。这样不依赖任何站点选择器。
    """
    def bodyish(s: str) -> bool:
        # 只认「够长」或「带句号」。不能用冒号 —— `当前位置： 首页 >` 也带冒号，
        # 一放行整段导航就削不掉了（这是第一版的实际失败）。
        return len(s) >= 20 or "。" in s

    i, j = 0, len(lines) - 1
    while i <= j and not bodyish(lines[i]):
        i += 1
    while j >= i and not bodyish(lines[j]):
        j -= 1
    return lines[i:j + 1] if i <= j else lines


def extract(page: str) -> tuple[str, str]:
    """通用正文提取：优先按已知容器，否则取"最长的一段连续文字"。

    不写死站点选择器 —— 写死了就等于只为这几个站调参，
    换个站又崩。这里用"文字量最大"作为唯一判据，对新站点也能用。
    """
    m = _TITLE.search(page)
    title = html.unescape(m.group(1)).strip() if m else ""
    # 站点后缀：`__2026年第15号国务院公报_中国政府网`、`|上海证券报`。
    # 先切 `__`（政府网公报的固定格式），再切单分隔符；切完太短说明
    # 主标题被切碎了（`技术参数_DJI Mavic 3 行业系列_...`），拼回前两段。
    parts = [p.strip() for p in re.split(r"_{2,}|\s*[_|｜]\s*", title) if p.strip()]
    if not parts:
        title = ""
    elif len(parts[0]) < 8 and len(parts) > 1:
        title = f"{parts[0]} {parts[1]}"
    else:
        title = parts[0]

    # 候选容器：常见正文 class/id
    cands: list[str] = []
    for pat in (r'<div[^>]+(?:class|id)="[^"]*(?:content|article|detail|main|text|body)[^"]*"[^>]*>(.*?)</div>\s*</div>',
                r'<article[^>]*>(.*?)</article>'):
        for mm in re.finditer(pat, page, re.S | re.I):
            cands.append(mm.group(1))
    # 兜底：整页
    cands.append(page)

    best, best_score = "", 0
    for c in cands:
        ls = _trim_nav(_lines(c))
        body = "\n\n".join(ls)
        # 打分：中文正文字数，避免选到导航栏或页脚
        cn = sum(len(re.findall(r"[\u4e00-\u9fff]", x)) for x in ls)
        if cn > best_score:
            best, best_score = body, cn
    return title, best


def main() -> int:
    if "--list" in sys.argv:
        for name, genre, site, url in TARGETS:
            print(f"{name:24} {genre:18} {site:16} {url}")
        return 0

    OUT.mkdir(parents=True, exist_ok=True)
    mpath = OUT / "manifest.json"
    manifest: list[dict] = json.loads(mpath.read_text(encoding="utf-8")) if mpath.exists() else []
    done = {m["name"] for m in manifest}

    for name, genre, site, url in TARGETS:
        if name in done:
            print(f"[已有] {name}")
            continue
        try:
            page = fetch(url)
        except Exception as exc:
            print(f"[失败] {name}: {type(exc).__name__} {exc}")
            continue
        title, text = extract(page)
        if len(text) < 500:
            print(f"[跳过·正文仅 {len(text)} 字] {name}")
            continue
        nums = len(re.findall(r"\d+(?:\.\d+)?", text))
        md = f"# {title or name}\n\n> 来源：{url}\n> 体裁：{genre}\n\n{text}\n"
        (OUT / f"{name}.md").write_text(md, encoding="utf-8")
        manifest.append({
            "name": name, "title": title, "genre": genre, "site": site, "url": url,
            "fetched_at": datetime.now().isoformat(timespec="seconds"),
            "chars": len(text), "numbers": nums,
            "sha1": hashlib.sha1(text.encode("utf-8")).hexdigest()[:12],
        })
        mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[OK] {name:24} {len(text):6d} 字  数值 {nums:4d}  {genre}")

    print(f"\n第三批留出集共 {len(manifest)} 份 -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
