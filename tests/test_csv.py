"""CSV 提取自检：每条断言对应一种"读错了但看不出来"的形态。

CSV 的坑和 Excel 不同：Excel 是格式（合并/百分比），CSV 是**编码和分隔符**。
两者都不会报错，只会让列名变成乱码或整行挤成一列 —— 图照样画得出来。

带对照组：规整的 CSV 必须原样读出，不许被"智能处理"改列名。

    python tests/test_csv.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docviz.config import Config                    # noqa: E402
from docviz.extractors import extract_file          # noqa: E402
from docviz.extractors.base import ExtractError     # noqa: E402
from docviz.planner.records import _looks_header    # noqa: E402

_OK = 0
_BAD = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global _OK, _BAD
    if cond:
        _OK += 1
        print(f"  ok   {name}")
    else:
        _BAD += 1
        print(f"  FAIL {name}  {detail}")


def _tmp(name: str) -> Path:
    return Path(tempfile.gettempdir()) / name


def test_sample(cfg: Config) -> None:
    print("\n[1] 样例：标题行 / 表头 / 行数")
    p = Path(__file__).with_name("sample_csv_roster.csv")
    if not p.exists():
        from make_csv_sample import build
        p = build()
    m = extract_file(p, cfg)
    check("识别为 csv", m.file_type == "csv", m.file_type)
    check("只有 1 张表", len(m.tables) == 1, str(len(m.tables)))
    head = m.tables[0].rows[0]
    check("标题行没有被当成表头", head[0] == "序号", str(head))
    check("表头被 `_looks_header` 认可", _looks_header(head), "列名会退化成 列1/列2")
    check("单位已包含在列名里", head[5] == "资助金额（万元）", head[5])
    check("记录数 15", len(m.tables[0].rows) - 1 == 15, str(len(m.tables[0].rows) - 1))
    check("没有乱码警告", not any("乱码" in w for w in m.warnings), str(m.warnings))


def test_gbk(cfg: Config) -> None:
    print("\n[2] GBK 编码（Excel 另存 CSV 的默认编码）")
    p = _tmp("docviz_gbk.csv")
    body = "城市,销售额,数量\n北京,1200,30\n上海,980,25\n广州,760,18\n"
    p.write_bytes(body.encode("gbk"))
    m = extract_file(p, cfg)
    head = m.tables[0].rows[0]
    check("中文列名没有乱码", head == ["城市", "销售额", "数量"], str(head))
    check("meta 记录了编码", m.meta.get("encoding") == "gb18030", str(m.meta.get("encoding")))
    check("非 UTF-8 会留一条提示", any("gb18030" in w for w in m.warnings), str(m.warnings))
    p.unlink(missing_ok=True)


def test_semicolon(cfg: Config) -> None:
    print("\n[3] 分号分隔（欧洲区域设置下 Excel 的默认）")
    p = _tmp("docviz_semi.csv")
    p.write_text("城市;销售额;数量\n北京;1200;30\n上海;980;25\n", encoding="utf-8")
    m = extract_file(p, cfg)
    check("按分号切开（不是挤成一列）", len(m.tables[0].rows[0]) == 3,
          str(m.tables[0].rows[0]))
    check("列名正确", m.tables[0].rows[0] == ["城市", "销售额", "数量"],
          str(m.tables[0].rows[0]))
    p.unlink(missing_ok=True)

    # Excel 会写一行 `sep=;` 作为提示，它不是数据
    p2 = _tmp("docviz_sep.csv")
    p2.write_text("sep=;\n城市;销售额\n北京;1200\n上海;980\n", encoding="utf-8")
    m2 = extract_file(p2, cfg)
    check("`sep=;` 提示行被吃掉", m2.tables[0].rows[0] == ["城市", "销售额"],
          str(m2.tables[0].rows[0]))
    p2.unlink(missing_ok=True)


def test_tsv(cfg: Config) -> None:
    print("\n[4] TSV：制表符分隔")
    p = _tmp("docviz_t.tsv")
    p.write_text("城市\t销售额\t数量\n北京\t1200\t30\n上海\t980\t25\n", encoding="utf-8")
    m = extract_file(p, cfg)
    check("制表符被识别", len(m.tables[0].rows[0]) == 3, str(m.tables[0].rows[0]))
    p.unlink(missing_ok=True)


def test_segments(cfg: Config) -> None:
    print("\n[5] 空行分隔的两张表")
    p = _tmp("docviz_seg.csv")
    p.write_text(
        "城市,销售额\n北京,1200\n上海,980\n\n部门,人数\n研发,120\n销售,80\n",
        encoding="utf-8")
    m = extract_file(p, cfg)
    check("切成 2 张表", len(m.tables) == 2, str(len(m.tables)))
    if len(m.tables) == 2:
        check("第二张表头没被污染", m.tables[1].rows[0] == ["部门", "人数"],
              str(m.tables[1].rows[0]))
    p.unlink(missing_ok=True)


def test_control(cfg: Config) -> None:
    print("\n[6] 对照组：规整 CSV 不许被改动")
    p = _tmp("docviz_ctrl.csv")
    p.write_text("城市,销售额,数量\n北京,1200,30\n上海,980,25\n广州,760,18\n",
                 encoding="utf-8")
    m = extract_file(p, cfg)
    check("列名原样保留", m.tables[0].rows[0] == ["城市", "销售额", "数量"],
          str(m.tables[0].rows[0]))
    check("没有凭空补单位", not any("（" in c for c in m.tables[0].rows[0]),
          str(m.tables[0].rows[0]))
    check("数值未被改写", m.tables[0].rows[1][1] == "1200", m.tables[0].rows[1][1])
    p.unlink(missing_ok=True)


def test_errors(cfg: Config) -> None:
    print("\n[7] 坏输入：报错要可读")
    p = _tmp("docviz_onecol.csv")
    p.write_text("这是一段纯文本\n没有逗号也没有制表符\n第二行还是文本\n", encoding="utf-8")
    try:
        extract_file(p, cfg)
        check("单列应报错", False)
    except ExtractError as exc:
        check("单列报错可读", "只有一列" in exc.message, exc.message)
        check("提示了怎么改", "txt" in exc.hint or ".md" in exc.hint, exc.hint)
    p.unlink(missing_ok=True)

    p2 = _tmp("docviz_blank.csv")
    p2.write_bytes(b"")
    try:
        extract_file(p2, cfg)
        check("空文件应报错", False)
    except ExtractError as exc:
        check("空文件报错可读", "空" in exc.message, exc.message)
    p2.unlink(missing_ok=True)


def main() -> int:
    cfg = Config.load()
    test_sample(cfg)
    test_gbk(cfg)
    test_semicolon(cfg)
    test_tsv(cfg)
    test_segments(cfg)
    test_control(cfg)
    test_errors(cfg)
    print(f"\n{_OK} 通过 / {_BAD} 失败")
    return 1 if _BAD else 0


if __name__ == "__main__":
    raise SystemExit(main())
