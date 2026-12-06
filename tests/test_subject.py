"""主体识别规则的夹具测试。

四条规则都是在留出集上"看到错例 → 反推结构 → 加判据"得到的，
所以每条都配对照组：既要证明该抽对的抽对了，也要证明**没把对的抽坏**。

  ① 数量词右邻名词   `8 个城市` → 城市（中心语在右边，不在左边窗口里）
  ② 值行继承上文标签 `915 克` → 上一行的「裸机重量」（参数表/规格表）
  ③ 增速回指上一分句 `营业收入48.6亿元，同比增长23.7%` → 营业收入
  ④ 及物谓词切分     `公司实现营业收入` → 营业收入；但 `覆盖率` 不能切成「率仅」

运行：python tests/test_subject.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docviz.planner.records import (  # noqa: E402
    _enum_subject, _is_value_line, _left_clause, _pick_subject,
    _subject_from_prev_clause,
)
from docviz.nlp.units import NUM_RE, parse_num  # noqa: E402


def _subj_at(sent: str, value: str) -> str:
    """按抽取器的调用方式取主体：定位数值 → 左窗口 → `_pick_subject`。"""
    idx = sent.find(value)
    assert idx >= 0, f"句子里找不到 {value!r}：{sent}"
    m = next((m for m in NUM_RE.finditer(sent) if m.start() == idx), None)
    assert m is not None, f"{value!r} 不是 NUM_RE 能匹配的数值：{sent}"
    v, u = parse_num(m)
    subj, _st = _pick_subject(_left_clause(sent, idx), {}, sent, idx, m.group(0), u)
    return subj


# (说明, 句子, 数值字面, 期望主体；None 表示"不该是这些值")
CASES: list[tuple[str, str, str, str]] = [
    # ---- ① 数量词右邻名词
    ("量词后名词", "以长三角地区 8 个城市为研究对象，分析绿地覆盖率与地表温度的关系。", "8", "城市"),
    ("量词后名词·的定语", "通过对 326 家中小企业的问卷调查，识别出三类主要阻碍。", "326", "中小企业"),
    ("量词后名词·长定语", "研究采集了 60 名母语为英语的学习者的语音样本。", "60", "学习者"),
    ("量词后名词·事件", "二是车间近半年已发生 3 起未遂事件，均未按规定上报。", "3", "未遂事件"),
    # 对照组：数量词后面是谓语 → 主体必须回到左边，不能取「位居首位」
    ("量词后是谓语·取左", "从省域分布看，北京市以 1860 项位居首位。", "1860", "北京市"),
    # 对照组：原文真有的阶段标签，不是等分桶
    ("量词后名词·行业", "全国共建成 12 个国家级零碳园区。", "12", "国家级零碳园区"),
    # ---- ③ 增速回指上一分句
    ("增速回指", "公司实现营业收入48.6亿元，同比增长23.7%。", "23.7", "营业收入"),
    ("增速回指·环比", "全国工业生产者出厂价格同比上涨5.0%，环比上涨1.2%。", "1.2", "工业生产者出厂价格"),
    # 对照组：水平值不走回指，主体就在本分句
    ("水平值不回指", "报告期内，节能降碳业务收入44,745.47万元。", "44,745.47", "节能降碳业务收入"),
    # ---- ④ 及物谓词切分（守卫）
    ("谓词切分·正常", "公司实现营业收入173,931.47万元。", "173,931.47", "营业收入"),
    # 对照组：`覆盖率` 在"覆盖"处切开只剩「率仅」，必须放弃切分
    ("谓词切分·名词内误切", "当前测试用例覆盖率仅为 61%。", "61", "覆盖率"),
    # 对照组：`工业增加值` 在"增加"处切开只剩「值」，必须放弃切分
    ("谓词切分·增加值", "全市工业增加值达到 1200 亿元。", "1200", "工业增加值"),
    # ---- ⑤ 「从 X 增/涨/降/减 到 Y」：Y 的主体在「从」之前
    ("从X增加到Y", "研发人员数量从 2023 年的 1240 人增加到 1560 人。", "1560", "研发人员数量"),
    ("从X涨到Y", "注册用户从 2022 年的 3.6 万人涨到 2024 年的 21 万人。", "21", "注册用户"),
    ("由X缩短至Y", "平均修复时长由 4.6 小时缩短至 2.8 小时。", "2.8", "平均修复时长"),
    ("从X减少到Y", "线上故障数量从上季度的 23 起减少到 14 起。", "14", "线上故障数量"),
    # ---- ⑥ 成词首字不能被当成虚词剥掉
    ("地方首字不丢", "地方高校立项 5240 项，占比 42.0%。", "5240", "地方高校立项"),
    ("一般首字不丢", "一般情况下 5 个工作日内可领取。", "5", "一般情况下"),
    # ---- ⑦ 产品型号：汉字与型号之间的空格不是词边界，型号数字不能剥
    ("型号空格", "清音 M2 仅 4.8 小时。", "4.8", "清音M2"),
    ("型号不剥数字", "悦听 Pro7 达到 9 小时。", "9", "悦听Pro7"),
    # ---- ⑧ 量词后跟「谓词+补语」：不能把「减少到」当主体
    ("量词后谓语", "线上故障数量从上季度的 23 起减少到 14 起。", "23", "故障"),
    # ---- ⑨ 后置中心语：数值后紧跟名词、左窗口以「的」收尾
    ("后置中心语", "当前覆盖率仅为 61%，低于部门设定的 80% 目标。", "80", "目标"),
    ("后置中心语·谓词+名词", "每日按应付金额的 0.5% 支付违约金；", "0.5", "违约金"),
    # ---- ⑩ 成词首字：月/地/年/一 不能被当时间/虚词前缀剥掉
    ("月活首字不丢", "2023 年的月活还有 8 万人。", "8", "月活"),
]


def main() -> int:
    bad = 0
    print(f"{'用例':22s} {'期望':14s} {'实际':14s}")
    for label, sent, val, want in CASES:
        got = _subj_at(sent, val)
        ok = want in got or got in want
        if not ok:
            bad += 1
        print(f"{'ok ' if ok else 'FAIL':4s}{label:18s} {want:14s} {got:14s}")

    # ---- ② 值行判定（参数表 / 规格表）
    value_lines = ["915 克", "45 分钟[4]", "长 221 毫米", "DJI Mavic 3E：915 克",
                   "6000 米（空载飞行）"]
    not_value = ["最大上升速度", "本项目预算为 320000 元，用于设备采购。",
                 "续航方面，三款产品差距较大"]
    print()
    for s in value_lines:
        ok = _is_value_line(s)
        bad += 0 if ok else 1
        print(f"{'ok ' if ok else 'FAIL':4s}值行  {s:24s} → {ok}")
    for s in not_value:
        ok = not _is_value_line(s)
        bad += 0 if ok else 1
        print(f"{'ok ' if ok else 'FAIL':4s}非值行 {s:24s} → {not _is_value_line(s)}")

    # ---- ③b 占比回指：`A 2870 项，占比 23.0%` —— 占比的主体也在上一分句
    print()
    prop_cases = [
        ("占比回指", "理学类项目 2870 项，占比 23.0%。", "23.0", "理学类项目"),
        ("占比回指·地方", "地方高校立项 5240 项，占比 42.0%。", "42.0", "地方高校立项"),
    ]
    for label, sent, val, want in prop_cases:
        got, _st = _subject_from_prev_clause(sent, sent.find(val), {})
        ok = want in got or got in want
        bad += 0 if ok else 1
        print(f"{'ok ' if ok else 'FAIL':4s}{label:18s} {want:14s} {got:14s}")

    # `年龄集中在 25 至 40 岁` —— 「年」不能当可剥前缀（年龄 ≠ 龄）。
    # 这里直接测 `_pick_subject`：`40 岁` 的「岁」不在单位表里，NUM_RE 定位不到。
    got, _st = _pick_subject("年龄集中在 ", {})
    ok = got.startswith("年龄")
    bad += 0 if ok else 1
    print(f"{'ok ' if ok else 'FAIL':4s}{'年龄首字不丢':16s} {'年龄…':14s} {got:14s}")

    # ---- ⑪ 枚举对齐：第 i 个数值的主体是第 i 个名字（两种语序）
    print()
    enum_cases = [
        ("枚举·名在前",
         "分别是声谷 A3、悦听 Pro7 与清音 M2，售价分别为 899 元、1099 元、799 元。",
         [("899", "声谷 A3"), ("1099", "悦听 Pro7"), ("799", "清音 M2")]),
        ("枚举·值在前",
         "售价分别为 799 元、899 元和 1099 元，分别是声谷 A3、悦听 Pro7 和清音 M2。",
         [("799", "声谷 A3"), ("899", "悦听 Pro7"), ("1099", "清音 M2")]),
    ]
    for label, sent, pairs in enum_cases:
        for val, want in pairs:
            got = _enum_subject(sent, sent.find(val))
            ok = got.replace(" ", "") == want.replace(" ", "")
            bad += 0 if ok else 1
            print(f"{'ok ' if ok else 'FAIL':4s}{label:16s} {want:12s} {got:12s}")

    print()
    if bad:
        print(f"✗ {bad} 个用例不符合预期")
        return 1
    print(f"✓ 主体规则夹具全部通过（{len(CASES)} 条句子 + {len(value_lines) + len(not_value)} 条值行）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
