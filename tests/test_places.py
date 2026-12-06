"""地名实体抽取规则的夹具测试（方向 A 续：places）。

地名的问题和机构/人名不同：**不是抽取错，而是切分错**。jieba 会把复合地名切成两段
（`浙江/ns 绍兴/ns`、`长三角/ns 地区/n`），也会把 2 字地名和普通名词混在一起
（`阳关` 是地名，`城市`/`外国`/`三省` 不是）。

三条规则（都在 `docviz/analyzers/entities.py`）：

  ① 相邻 ns 合并       `浙江绍兴`、`西北五省`（第二段本身是完整地名时不并，
                       否则会造出 `中国甘肃省` 这种冗余复合名）
  ② ns + 地理通名      `长三角` + `地区`
  ③ 2 字地名只认强后缀  `阳关`/`沙县`/`瓜州` 要；`城市`/`外国`/`三省`/`蓝海`/`重镇` 不要
  ④ nz 景点名          `月牙泉`（jieba 标 nz 而不是 ns）

运行：python tests/test_places.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docviz.config import Config  # noqa: E402
from docviz.extractors import extract_file  # noqa: E402
from docviz.analyzers.entities import extract_entities  # noqa: E402


def _places_of(text: str) -> list[str]:
    cfg = Config.load()
    cfg.llm.enabled = False
    cfg.llm.subject_resolve = False
    cfg.llm.subject_auto = False
    cfg.llm.extract_resolve = False
    cfg.min_text_chars = 0          # 夹具句子很短，别被"正文太短"挡掉
    tmp = Path(tempfile.gettempdir()) / "docviz_place_fixture.md"
    # 加一个标题：Markdown 提取器要求有正文块，单行裸文本会被判成 front matter
    tmp.write_text("# 地理志\n\n" + text, encoding="utf-8")
    try:
        ents = extract_entities(extract_file(str(tmp), cfg), cfg)
    finally:
        tmp.unlink(missing_ok=True)
    return [x["name"] for x in ents["places"]]


# (说明, 文本, 必须包含的地名, 必须不出现的地名)
CASES: list[tuple[str, str, list[str], list[str]]] = [
    # ① 相邻 ns 合并
    ("相邻ns·浙江绍兴", "浙江绍兴是历史文化名城，历史悠久。", ["浙江绍兴"], []),
    ("相邻ns·西北五省", "西北五省遭遇持续干旱，农业受到影响。", ["西北五省"], []),
    # ② ns + 地理通名
    ("ns+地区·长三角", "长三角地区气温上升明显，降水偏少。", ["长三角地区"], []),
    # ③ 2 字地名强后缀
    ("2字·阳关", "阳关位于敦煌以西，是古代关隘。", ["阳关"], []),
    ("2字·瓜州", "此地因地产好瓜得名瓜州。", ["瓜州"], []),
    # ④ nz 景点名
    ("nz·月牙泉", "月牙泉位于鸣沙山北麓，形似新月。", ["月牙泉"], []),
    # 对照组：普通名词不许当地名
    ("对照·城市", "城市人口不断增加，交通压力加大。", [], ["城市"]),
    ("对照·外国", "外国游客逐年增多，旅游收入上升。", [], ["外国"]),
    ("对照·三省", "三省交界处地势平坦，交通便利。", [], ["三省"]),
    ("对照·蓝海", "这片蓝海市场仍有增长空间。", [], ["蓝海"]),
]


def main() -> int:
    bad = 0
    for note, text, must, must_not in CASES:
        got = _places_of(text)
        miss = [x for x in must if x not in got]
        extra = [x for x in must_not if x in got]
        ok = not miss and not extra
        bad += 0 if ok else 1
        detail = f"应含{miss}" if miss else (f"不应含{extra}" if extra else "ok")
        print(f"{'ok ' if ok else 'FAIL':4s}{note:18s} {got}  {detail}")
    if bad:
        print(f"\n✗ {bad} 个用例失败")
        return 1
    print(f"\n✓ 地名规则夹具全部通过（{len(CASES)} 条，含 4 条对照组）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
