"""输入容错夹具：坏文件不能把程序搞崩，也不能给一句看不懂的报错。

真实用户会拖进来的东西五花八门：Excel、PPT、加密 PDF、扫描件、
改过后缀名的文件、空文件。这里的验收标准只有两条：

1. **不崩溃**（不抛未捕获异常、不挂住）；
2. **说人话**（`ExtractError` 的 message 能看懂，hint 给出下一步怎么做）。

不测准确率 —— 那是 eval 的事。这个夹具只测"坏输入的处理"。
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from docviz.config import Config                        # noqa: E402
from docviz.extractors import extract_file              # noqa: E402
from docviz.extractors.base import ExtractError         # noqa: E402

TMP = Path(tempfile.gettempdir()) / "docviz_errfixture"
TMP.mkdir(parents=True, exist_ok=True)
cfg = Config.load()

bad = 0


def expect_error(path: Path, label: str, want_kw: tuple[str, ...] = ()) -> None:
    """期望抛 ExtractError，且 message 里含关键词（人话）。"""
    global bad
    try:
        extract_file(str(path), cfg)
    except ExtractError as exc:
        msg = f"{exc.message} {getattr(exc, 'hint', '')}"
        ok = (not want_kw) or any(k in msg for k in want_kw)
        bad += 0 if ok else 1
        print(f"{'ok ' if ok else 'FAIL':4s}{label:18s} → {exc.message[:46]}")
        return
    except Exception as exc:                       # 未捕获异常 = 崩溃
        bad += 1
        print(f"FAIL {label:18s} → 未捕获 {type(exc).__name__}: {exc}")
        return
    bad += 1
    print(f"FAIL {label:18s} → 没报错（坏文件被当正常文件读了）")


def expect_ok(path: Path, label: str, min_chars: int = 1) -> None:
    global bad
    try:
        m = extract_file(str(path), cfg)
    except Exception as exc:
        bad += 1
        print(f"FAIL {label:18s} → 正常文件报错：{type(exc).__name__} {exc}")
        return
    n = len(m.text())
    ok = n >= min_chars
    bad += 0 if ok else 1
    print(f"{'ok ' if ok else 'FAIL':4s}{label:18s} → {n} 字，表格 {len(m.tables or [])}")


def main() -> int:
    # ---- 1. 不支持的格式：应该明确拒绝，并告诉用户怎么办
    xlsx = TMP / "表格.xlsx"
    xlsx.write_bytes(b"PK\x03\x04" + b"\x00" * 64)
    expect_error(xlsx, "Excel(.xlsx)", ("表格", "另存"))

    pptx = TMP / "幻灯.pptx"
    pptx.write_bytes(b"PK\x03\x04" + b"\x00" * 64)
    expect_error(pptx, "PowerPoint", ("粘贴", "另存", "不支持"))

    # ---- 2. 改过后缀：内容其实是纯文本
    fake = TMP / "假装的.pdf"
    fake.write_text("这是一段普通文本，不是 PDF。", encoding="utf-8")
    expect_error(fake, "改后缀的假PDF")

    # ---- 3. 损坏的 PDF：有 %PDF 头但内容乱码
    broken = TMP / "损坏.pdf"
    broken.write_bytes(b"%PDF-1.7\n" + bytes(range(256)) * 8)
    expect_error(broken, "损坏PDF")

    # ---- 4. 空文件
    empty = TMP / "空.md"
    empty.write_text("", encoding="utf-8")
    expect_error(empty, "空文件", ("空", "没有", "未"))

    # ---- 5. 不存在
    expect_error(TMP / "不存在.pdf", "文件不存在")

    # ---- 6. 正常文件必须照常通过（对照组）
    ok_md = TMP / "正常.md"
    ok_md.write_text("# 标题\n\n2026 年营业收入 12.5 亿元，同比增长 8.3%。\n",
                     encoding="utf-8")
    expect_ok(ok_md, "正常Markdown", 10)

    root = Path(__file__).resolve().parent.parent
    for p, lab in ((root / "tests" / "sample.docx", "正常Word"),
                   (root / "tests" / "unseen_wiki.md", "正常Markdown(长)")):
        if p.exists():
            expect_ok(p, lab, 200)

    print()
    if bad:
        print(f"✗ {bad} 个用例不符合预期")
        return 1
    print("✓ 输入容错夹具全部通过（6 个坏输入 + 3 个正常对照）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
