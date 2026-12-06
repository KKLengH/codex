"""审计 gold 的符号约定：标成 +X 的事实，原文是不是"下降 X"。

背景：`下降1.8%` 这条事实的数值应该是 +1.8 还是 -1.8，gold 里两种写法都存在 ——
`gold_heldout2` 写 -1.8，`gold_heldout` 写 8.1（主体里带"同比"，数值记绝对值）。
两套约定混着用，任何"召回率"都没有可比性：系统只能选一种。

这个脚本不改任何东西，只把**符号与原文方向矛盾**的条目标出来，供人工复核。
判据复用 `nlp.direction`，与抽取侧同一口径 —— 否则审计和系统会各说各话。

用法：
    python tests/eval/audit_sign.py
    python tests/eval/audit_sign.py --gold-dir gold_heldout --write   # 按检出结果改写
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import eval as E                                            # noqa: E402
from docviz.nlp.direction import sign_at, sign_of          # noqa: E402
from docviz.nlp.units import NUM_RE, parse_num             # noqa: E402
from docviz.planner.records import _left_clause            # noqa: E402


def _detect(text: str, value: float) -> int:
    """在原文里找这个数值，返回它所在位置的**方向符号**。

    同一个数值可能出现在多处（正文 + 表格），取第一个方向非 0 的：
    表格竖排里数值脱离上下文，方向判不出来，不能因此否掉正文那一处。
    """
    fallback = 0
    for m in NUM_RE.finditer(text):
        v, _u = parse_num(m)
        if v is None or not E._same_value(abs(v), abs(value)):
            continue
        s = sign_at(text, m.start()) or sign_of(_left_clause(text, m.start()))
        if s:
            return s
        fallback = s
    if fallback:
        return fallback
    # NUM_RE 要求"数字+单位"，区间左端（"0.5 至 0.8 摄氏度"里的 0.5）它认不出来，
    # 只靠它审计就会漏掉这一半。补一遍裸数字扫描，但跳过年份与序数 —— 那两类
    # 不是度量值，把它们当事实方向会引入噪声。
    for m in re.finditer(r"\d{1,9}(?:[.,]\d{1,3})?", text):
        try:
            v = float(m.group(0).replace(",", ""))
        except ValueError:
            continue
        if not E._same_value(abs(v), abs(value)):
            continue
        if re.fullmatch(r"(19|20)\d{2}", m.group(0)):
            continue
        if text[:m.start()].rstrip().endswith("第"):
            continue
        s = sign_at(text, m.start()) or sign_of(_left_clause(text, m.start()))
        if s:
            return s
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold-dir", default="")
    ap.add_argument("--write", action="store_true", help="按检出结果改写 gold 的符号")
    args = ap.parse_args()

    dirs = [Path(__file__).parent / args.gold_dir] if args.gold_dir else sorted(
        p for p in Path(__file__).parent.glob("gold*") if p.is_dir())

    total = bad = 0
    for gdir in dirs:
        files = sorted(gdir.glob("*.json"))
        if not files:
            continue
        print(f"\n=== {gdir.name} ===")
        for f in files:
            gold = json.loads(f.read_text(encoding="utf-8"))
            doc = ROOT / gold["doc"]
            if not doc.exists():
                continue
            text = doc.read_text(encoding="utf-8", errors="ignore")
            changed = []
            for item in gold.get("triples") or []:
                total += 1
                val = float(item["value"])
                s = _detect(text, val)
                if s == 0:
                    continue
                want = abs(val) * (1 if s > 0 else -1)
                if E._same_value(val, want):
                    continue
                bad += 1
                changed.append((item["subject"], val, want))
            if changed:
                print(f"  {f.stem}（{gold.get('genre','')}）符号不符 {len(changed)} 条：")
                for subj, old, new in changed[:12]:
                    print(f"     {subj:32} {old:>8} → {new:>8}")
                if args.write:
                    for item in gold.get("triples") or []:
                        for subj, old, new in changed:
                            if item["subject"] == subj and float(item["value"]) == old:
                                item["value"] = new
                    f.write_text(json.dumps(gold, ensure_ascii=False, indent=1),
                                 encoding="utf-8")
                    print("     [已改写]")
    print(f"\n共审 {total} 条，符号与原文方向矛盾 {bad} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
