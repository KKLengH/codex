"""用模型给"未识别的高校"标注省份，存成本地数据表。

## 为什么需要这个

立项名单里**没有省份列**，只能从校名推。规则能覆盖 87.4%：
- 校名含省名（`四川大学`）
- 校名含城市名（`厦门大学` → 福建）
- 校名是已知简称（`复旦` → 上海）

剩下 12.6% 是 `西南政法大学`、`曲阜师范大学`、`石河子大学` 这类——
**规则判不出来，但模型肯定知道**（这些都是真实高校）。

## 三条纪律

1. **模型只标它确定的**：prompt 里明确说"不确定就留空，不要猜"。
2. **规则交叉校验**：如果单位名里含已知城市名（`曲阜` → 山东），
   模型标的省必须一致，否则丢弃。
3. **结果落盘**：`docviz/data/univ_province.json`，以后直接查表，
   **不用每次重跑模型**。这张表是人可以看、可以改的。

## 用法

    python tools/build_univ_province.py 名单.pdf [更多.pdf]
    python tools/build_univ_province.py --merge   # 把新标的结果并进已有表
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docviz.analyzers.entities import extract_entities          # noqa: E402
from docviz.analyzers.roster_insight import (                   # noqa: E402
    _CITY_TO_PROVINCE, _PROVINCES, _merge_affiliates, _province_of,
)
from docviz.config import Config                                # noqa: E402
from docviz.extractors import extract_file                      # noqa: E402
from docviz.planner import build_recordsets                     # noqa: E402

DATA = Path(__file__).resolve().parents[1] / "docviz" / "data" / "univ_province.json"

_SYS = """你会看到一批中国高校 / 科研机构的名字。请标注每个单位所在的省份（省级行政区）。

【硬性要求】
1. 只输出 JSON：{"单位名": "省份", ...}
2. 省份用**简称**：北京、上海、天津、重庆、河北、山西、内蒙古、辽宁、吉林、黑龙江、
   江苏、浙江、安徽、福建、江西、山东、河南、湖北、湖南、广东、广西、海南、
   四川、贵州、云南、西藏、陕西、甘肃、青海、宁夏、新疆
3. **不确定就写空字符串 ""，绝对不要猜。**
4. 党校 / 社科院 / 研究院按实际所在地标。

注意：有些单位名含地名（`曲阜师范大学` 在山东），有些完全不含（`复旦` 在上海）。"""

_BATCH = 50


def collect(paths: list[str], cfg) -> list[str]:
    """从名单里收集"规则判不出省份"的单位名。"""
    out: set[str] = set()
    for p in paths:
        m = extract_file(p, cfg)
        ents = extract_entities(m, cfg)
        for rs in build_recordsets(m, ents, {"entities": ents}, cfg):
            if rs.source != "table":
                continue
            col = next((c for c in rs.columns
                        if "单位" in c or "学校" in c), "")
            if not col:
                continue
            for r in rs.rows:
                v = _merge_affiliates(str(r.get(col, "")).strip())
                if v and not _province_of(v):
                    out.add(v)
    return sorted(out)


def _check(name: str, prov: str) -> tuple[bool, str]:
    """校验模型标的省份。"""
    if prov not in _PROVINCES:
        return False, f"省份不在 34 个里：{prov}"
    # 规则交叉校验：名字里含已知城市 → 必须一致
    for city, p2 in _CITY_TO_PROVINCE.items():
        if city in name and p2 != prov:
            return False, f"名字含「{city}」应在 {p2}，模型标了 {prov}"
    return True, ""


def label(names: list[str], cfg) -> dict[str, str]:
    from docviz.analyzers.llm_extract import chat_json

    got: dict[str, str] = {}
    for i in range(0, len(names), _BATCH):
        chunk = names[i:i + _BATCH]
        try:
            out = chat_json(_SYS, "单位名：\n" + "\n".join(chunk), cfg,
                            temperature=0.0,
                            audit=getattr(cfg, "llm_audit", None))
        except Exception as e:
            print(f"  批次 {i // _BATCH + 1} 失败：{type(e).__name__}")
            continue
        if not isinstance(out, dict):
            continue
        pool = set(chunk)
        for k, v in out.items():
            k = str(k).strip()
            v = str(v or "").strip()
            if k not in pool or not v:
                continue
            ok, why = _check(k, v)
            if ok:
                got[k] = v
            else:
                print(f"  丢弃 {k} → {v}（{why}）")
        print(f"  批次 {i // _BATCH + 1}: 标了 {len(got)}/{len(names)}")
    return got


def main() -> int:
    ap = argparse.ArgumentParser(description="用模型给高校标省份")
    ap.add_argument("docs", nargs="*", help="名单文件（可多份）")
    ap.add_argument("--merge", action="store_true", help="并进已有表")
    args = ap.parse_args()

    cfg = Config.load()
    if not cfg.llm.extract_ready:
        print("没有可用的模型配置")
        return 1

    names = collect(args.docs, cfg) if args.docs else []
    if not names:
        print("没有需要标注的单位（规则已经全覆盖，或没传文档）")
        return 0
    print(f"待标注 {len(names)} 个单位")

    got = label(names, cfg)
    if not got:
        print("模型没标出任何单位")
        return 1

    old: dict[str, str] = {}
    if args.merge and DATA.exists():
        old = json.loads(DATA.read_text(encoding="utf-8"))
    merged = {**old, **got}
    DATA.parent.mkdir(parents=True, exist_ok=True)
    DATA.write_text(json.dumps(merged, ensure_ascii=False, indent=1, sort_keys=True),
                    encoding="utf-8")
    print(f"\n已写入 {DATA}：{len(merged)} 条（本次新增 {len(set(got) - set(old))}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
