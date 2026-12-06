"""为留出集写 gold。

标注规则见 tests/eval/GUIDELINE.md（与老语料同一套）：
- 只标"核心事实"，不追求穷举；
- 主体必须是句内对象，不做句外抽象；计量单位不是对象；
- 值按人的读法换算（"625亿元" → 62500000000）。

本脚本只在**跑系统之前**执行一次，用于冻结答案。
"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / "gold_heldout"
OUT.mkdir(exist_ok=True)

E = 8          # 亿
W = 4          # 万

GOLD: dict[str, dict] = {
    "10719832": {
        "genre": "突发新闻",
        "note": "中新网西藏巴青地震首场发布会报道。数字密集、主体藏在量词后面（339户、12489人）。",
        "triples": [
            {"subject": "地震震级", "value": 7.0},
            {"subject": "遇难人数", "value": 16},
            {"subject": "受伤人数", "value": 76},
            {"subject": "房屋倒塌及受损户数", "value": 339},
            {"subject": "受损牲畜棚圈", "value": 20},
            {"subject": "已转移民众", "value": 12489},
            {"subject": "投入救援力量", "value": 5000},
            {"subject": "板房", "value": 2000},
            {"subject": "帐篷", "value": 3408},
            {"subject": "折叠床", "value": 2821},
            {"subject": "棉被", "value": 4280},
            {"subject": "棉衣裤", "value": 3300},
            {"subject": "军大衣", "value": 3820},
            {"subject": "藏袍", "value": 694},
            {"subject": "取暖炉", "value": 300},
            {"subject": "发电机", "value": 4},
            {"subject": "已搭建安置点", "value": 18},
            {"subject": "医疗救援人员", "value": 139},
            {"subject": "救护车", "value": 40},
            {"subject": "移动CT车", "value": 1},
            {"subject": "应急治疗药品种类", "value": 354},
            {"subject": "应急治疗药品份数", "value": 5283},
            {"subject": "排查道路条数", "value": 12},
            {"subject": "排查道路里程公里数", "value": 1700},
            {"subject": "排查桥梁", "value": 201},
            {"subject": "排查涵洞", "value": 324},
            {"subject": "发现隐患处数", "value": 11},
        ],
    },
    "10719511": {
        "genre": "消费辟谣报道",
        "note": "叙述型，全文只有两个真正的计量事实，其余全是日期与话术。用来检验系统会不会硬凑。",
        "triples": [
            {"subject": "第四批消费品以旧换新资金", "value": 625 * 10 ** E},
            {"subject": "国补补贴标准", "value": 15},
        ],
    },
    "10719602": {
        "genre": "国际时政分析",
        "note": "数字散落在长句里，且多为'倍数/占比'型（2.3倍、GDP的3.5%），主体要靠语义推断。",
        "triples": [
            {"subject": "2026财年日本防卫预算", "value": 9 * 10 ** 12},
            {"subject": "美方要求的防卫费占GDP比重", "value": 3.5},
            {"subject": "日本防卫费年均增幅", "value": 5},
            {"subject": "日本经济平均增长率", "value": 0.5},
            {"subject": "防卫费提至GDP3.5%后的年开支", "value": 20 * 10 ** 12},
            {"subject": "日本政府债务总额相当于GDP倍数", "value": 2},
            {"subject": "日本经济体量相对韩国倍数", "value": 2.3},
            {"subject": "入境人员签证费提高倍数", "value": 5},
            {"subject": "日本绿卡办理费用提高倍数", "value": 20},
        ],
    },
    "10719615": {
        "genre": "公示公告",
        "note": "典型的'总数 + 分等级构成'，等级名就是主体。含邮编/电话这类非度量数字。",
        "triples": [
            {"subject": "拟获奖作品", "value": 380},
            {"subject": "特别奖", "value": 3},
            {"subject": "一等奖", "value": 72},
            {"subject": "二等奖", "value": 117},
            {"subject": "三等奖", "value": 188},
        ],
    },
    "10719750": {
        "genre": "财经短讯",
        "note": "一句话里塞了 5 组'期限—金额—利率'，是论元归位最难的一类：同一个数附近有多个候选主体。",
        "triples": [
            {"subject": "2026年第五期人民币国债发行规模", "value": 155 * 10 ** E},
            {"subject": "认购倍数", "value": 3.43},
            {"subject": "2年期国债发行额", "value": 40 * 10 ** E},
            {"subject": "2年期国债发行利率", "value": 1.24},
            {"subject": "3年期国债发行额", "value": 50 * 10 ** E},
            {"subject": "3年期国债发行利率", "value": 1.28},
            {"subject": "5年期国债发行额", "value": 40 * 10 ** E},
            {"subject": "5年期国债发行利率", "value": 1.38},
            {"subject": "10年期国债发行额", "value": 25 * 10 ** E},
            {"subject": "10年期国债发行利率", "value": 1.67},
        ],
    },
    "t20261019_1965613": {
        "genre": "统计月报",
        "note": "规整的'指标名 + 数值'，但同一句里有产量、同比、日均三个数，主体各不相同。",
        "triples": [
            {"subject": "9月规上工业原煤产量", "value": 3.9 * 10 ** E},
            {"subject": "原煤产量同比降幅", "value": 6.8},
            {"subject": "原煤日均产量", "value": 1284 * 10 ** W},
            {"subject": "1—9月规上工业原煤产量", "value": 34.5 * 10 ** E},
            {"subject": "9月规上工业原油产量", "value": 1821 * 10 ** W},
            {"subject": "原油产量同比增速", "value": 2.2},
            {"subject": "原油日均产量", "value": 60.7 * 10 ** W},
            {"subject": "1—9月规上工业原油产量", "value": 16460 * 10 ** W},
            {"subject": "9月规上工业原油加工量", "value": 5748 * 10 ** W},
            {"subject": "9月规上工业天然气产量", "value": 210 * 10 ** E},
            {"subject": "9月规上工业发电量", "value": 8294 * 10 ** E},
            {"subject": "1—9月规上工业发电量", "value": 74916 * 10 ** E},
            {"subject": "规模以上工业统计门槛", "value": 2000 * 10 ** W},
        ],
    },
    "t20261019_1965611": {
        "genre": "统计季报",
        "note": "行业名就是主体，且大量行业名长度超过规则窗口（'计算机、通信和其他电子设备制造业'）。",
        "triples": [
            {"subject": "全国规模以上工业产能利用率", "value": 73.1},
            {"subject": "采矿业产能利用率", "value": 69.5},
            {"subject": "制造业产能利用率", "value": 73.3},
            {"subject": "电力热力燃气及水生产和供应业产能利用率", "value": 72.6},
            {"subject": "煤炭开采和洗选业产能利用率", "value": 64.8},
            {"subject": "食品制造业产能利用率", "value": 70.8},
            {"subject": "纺织业产能利用率", "value": 75.1},
            {"subject": "汽车制造业产能利用率", "value": 66.2},
            {"subject": "计算机通信和其他电子设备制造业产能利用率", "value": 80.2},
            {"subject": "调查涉及规模以上工业企业数", "value": 11 * 10 ** W},
        ],
    },
    "t20261014_1965477": {
        "genre": "统计月报",
        "note": "CPI 发布稿：同一份文档里既有正文叙述又有大表，且正文里有'下降8.1%'这种方向词隔在主体与数之间。",
        "triples": [
            {"subject": "全国居民消费价格同比涨幅", "value": 0.9},
            {"subject": "城市CPI同比涨幅", "value": 0.9},
            {"subject": "农村CPI同比涨幅", "value": 0.8},
            {"subject": "食品价格同比", "value": 1.7},
            {"subject": "非食品价格同比", "value": 1.5},
            {"subject": "消费品价格同比", "value": 1.0},
            {"subject": "服务价格同比", "value": 0.8},
            {"subject": "全国居民消费价格环比涨幅", "value": 0.2},
            {"subject": "鲜菜价格同比", "value": 8.1},
            {"subject": "畜肉类价格同比", "value": 3.7},
            {"subject": "猪肉价格同比", "value": 10.0},
            {"subject": "蛋类价格同比", "value": 14.3},
            {"subject": "交通通信价格同比", "value": 4.3},
            {"subject": "医疗保健价格同比", "value": 2.7},
            {"subject": "其他用品及服务价格同比", "value": 5.9},
            {"subject": "基本分类数", "value": 268},
            {"subject": "价格调查点数", "value": 12 * 10 ** W},
        ],
    },
}


def main() -> None:
    for name, g in GOLD.items():
        data = {
            "doc": f"tests/eval/heldout/{name}.md",
            "genre": g["genre"],
            "note": g["note"],
            "entities": None,
            "triples": g["triples"],
            "events": None,
        }
        p = OUT / f"{name}.json"
        p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[OK] {p.name}  {len(g['triples'])} 条 gold")
    print(f"\n共 {len(GOLD)} 份 -> {OUT}")


if __name__ == "__main__":
    main()
