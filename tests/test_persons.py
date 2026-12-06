"""人名实体抽取规则的夹具测试（方向 A 续：persons）。

jieba 的 nr 标注噪声很大，两类错法方向相反：
  * **误报**：谓语短语被标 nr（`查明`/`高达`/`东渐`/`明显改善`），
    常用名词被标 nr（`柳树`/`沙滩`/`索引`/`养老`/`申请人`/`车间`）。
    它们首字往往恰好是姓氏（查/高/东/明/柳/沙/索/养/申/车），
    "首字是姓氏"这条判据完全挡不住。
  * **漏报**：姓名被切成「姓/nr + 名/a|n|v」（`陈/nr 守拙/a`），
    或 jieba 把后一个字并进来（`张骞通` / `玄奘西`）。

所以规则分两半：`_is_name` 管误报，姓氏合名 + 并名切尾管漏报。
每条都配对照组。

运行：python tests/test_persons.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docviz.analyzers.entities import _is_name, _trim_name_tail  # noqa: E402
from docviz.config import Config  # noqa: E402
from docviz.extractors import extract_file  # noqa: E402
from docviz.analyzers.entities import extract_entities  # noqa: E402


# (说明, 词, 上下文, 期望；True = 应判为人名)
NAME_CASES: list[tuple[str, str, str, bool]] = [
    # ---- 该认的（留出集里真实出现过的人名）
    ("真名·三字", "陈守拙", "", True),
    ("真名·三字2", "张明远", "", True),
    ("真名·三字3", "孙立言", "", True),
    ("真名·二字", "宋纤", "", True),
    ("真名·生僻姓", "氾腾", "", True),
    ("真名·生僻名", "李暠", "", True),
    ("真名·法名（非姓氏首字）", "玄奘", "", True),
    ("真名·三字4", "王圆箓", "", True),
    ("真名·音译", "斯坦因", "", True),
    ("真名·常见名", "王建设", "", True),
    # ---- 该挡的：谓语短语被标 nr
    ("谓语·查明", "查明", "", False),
    ("谓语·高达", "高达", "", False),
    ("谓语·东渐", "东渐", "", False),
    ("谓语·副词开头", "明显改善", "", False),
    ("谓语·严格执行", "严格执行", "", False),
    ("谓语·任+序数", "任首任", "", False),
    # ---- 该挡的：常用名词被标 nr
    ("名词·柳树", "柳树", "", False),
    ("名词·沙滩", "沙滩", "", False),
    ("名词·索引", "索引", "", False),
    ("名词·养老", "养老", "", False),
    ("名词·申请人", "申请人", "", False),
    ("名词·车间", "车间", "", False),
    ("名词·管理层", "管理层", "", False),
    # ---- 位置判据（必须看上下文，只看词本身分不出来）
    ("位置·后跟数字", "高达", "年蒸发量高达2486毫米。", False),
    ("位置·后跟了", "查明", "经调查查明了原因。", False),
    ("位置·被达到支配", "高峰", "游客量达到高峰。", False),
    ("位置·后跟时间名词", "高峰", "夏季空调使用高峰时段。", False),
    # ---- 对照组：同样的词在普通人名位置必须放行
    ("对照·高峰作人名", "高峰", "高峰主任主持会议。", True),
]

# 并名切尾：(原词, 期望)
TAIL_CASES: list[tuple[str, str]] = [
    ("张骞通", "张骞"),      # 张骞通西域
    ("玄奘西", "玄奘"),      # 玄奘西行
    ("王小明", "王小明"),    # 尾字不在切尾集合，不许动
    ("李建国", "李建国"),
]


def _check_name() -> int:
    bad = 0
    for note, w, ctx, want in NAME_CASES:
        got = _is_name(w, ctx)
        if got != want:
            print(f"FAIL {note}: {w!r} ctx={ctx!r} → {got}，期望 {want}")
            bad += 1
        else:
            print(f"ok   {note:26s} {w} → {got}")
    return bad


def _check_tail() -> int:
    bad = 0
    for raw, want in TAIL_CASES:
        got = _trim_name_tail(raw)
        if got != want:
            print(f"FAIL 并名切尾: {raw!r} → {got!r}，期望 {want!r}")
            bad += 1
        else:
            print(f"ok   并名切尾 {raw} → {got}")
    return bad


def _persons_of(text: str) -> list[str]:
    cfg = Config.load()
    cfg.llm.enabled = False
    cfg.llm.subject_resolve = False
    cfg.llm.subject_auto = False
    cfg.llm.extract_resolve = False
    tmp = Path(tempfile.gettempdir()) / "docviz_person_fixture.md"
    tmp.write_text(text, encoding="utf-8")
    try:
        ents = extract_entities(extract_file(str(tmp), cfg), cfg)
    finally:
        tmp.unlink(missing_ok=True)
    return [x["name"] for x in ents["persons"]]


def _check_e2e() -> int:
    """端到端：合名通道要能从真实句子里拼出人名，且不把常用名词拼进来。"""
    bad = 0

    got = _persons_of(
        "# 会议纪要\n\n张明远、孙立言参加会议。张明远表示同意，孙立言负责记录。\n"
    )
    miss = [n for n in ("张明远", "孙立言") if n not in got]
    if miss:
        print(f"FAIL 端到端·合名: 漏了 {miss}，实得 {got}")
        bad += 1
    else:
        print(f"ok   端到端·合名 → {got}")

    # 对照组：常用名词一个都不许变成人名
    got2 = _persons_of(
        "# 随笔\n\n柳树抽出新芽，沙滩上很热。车间主任严格执行规定，索引很清楚。\n"
    )
    if got2:
        print(f"FAIL 端到端·常用名词: 造出了假人名 {got2}")
        bad += 1
    else:
        print(f"ok   端到端·常用名词不造人名 → {got2}")

    return bad


def main() -> int:
    bad = _check_name() + _check_tail() + _check_e2e()
    if bad:
        print(f"\n✗ {bad} 个用例失败")
        return 1
    print(f"\n✓ 人名规则夹具全部通过（{len(NAME_CASES)} 条判定 + "
          f"{len(TAIL_CASES)} 条切尾 + 2 条端到端）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
