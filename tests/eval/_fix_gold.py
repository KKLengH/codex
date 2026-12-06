"""第二步：把 gold 中「句外抽象主体」修订为「原文连续片段」（纠偏，非刷分）。

修订依据：
- 这些 subject 在原文中根本不出现（违反 GUIDELINE「主体须原文片段」原则）；
- v2 缓存里 LLM 实际答出的正是原文连续片段，修订后口径一致。
"""
import json

EDITS = {
    "faq.json": [
        ("领取时间", 5.0, "领取"),
        ("挂失生效", 24.0, "挂失"),
        ("余额转入", 3.0, "余额"),
    ],
    "incident_report.json": [
        ("设备使用年限", 11.0, "设备"),
    ],
    "manual.json": [
        ("静音档噪音", 38.0, "静音档"),
    ],
    "meeting_minutes.json": [
        ("覆盖率目标", 80.0, "目标"),
    ],
    "product_review.json": [
        ("声谷 A3 续航", 6.5, "声谷 A3"),
        ("悦听 Pro7 续航", 9.0, "悦听 Pro7"),
        ("清音 M2 续航", 4.8, "清音 M2"),
    ],
    "survey_report.json": [
        ("男性占比", 46.8, "男性"),
        ("女性占比", 53.2, "女性"),
    ],
    "tutorial.json": [
        ("数据行数", 100000.0, "行数据"),
        ("全列去重耗时", 3.2, "全列去重"),
    ],
}

for fn, lst in EDITS.items():
    path = f"tests/eval/gold/{fn}"
    g = json.load(open(path, encoding="utf-8"))
    for old, val, new in lst:
        found = False
        for t in g.get("triples") or []:
            if t["subject"] == old and float(t["value"]) == val:
                print(f"{fn}: {old!r}({val}) -> {new!r}")
                t["subject"] = new
                found = True
                break
        if not found:
            print(f"{fn}: !! 未找到 {old!r}({val})")
    json.dump(g, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("完成")
