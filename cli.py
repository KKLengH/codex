"""命令行入口：python cli.py report 文档.pdf -o 报告.html"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from docviz.config import Config
from docviz.extractors.base import ExtractError
from docviz.pipeline import analyze_file
from docviz.report.builder import render_report


def _print_result(result: dict) -> None:
    ov = result.get("overview") or {}
    print("-" * 58)
    print(f"文档：{result['doc']['title']}（{result['doc']['type']}）")
    print(
        f"字数 {ov.get('char_total', 0)} · 段落 {ov.get('paragraphs', 0)} · "
        f"句子 {ov.get('sentences', 0)} · 章节 {len(result['doc']['chapters'])}"
    )
    print(f"耗时 {result.get('elapsed')} 秒")
    if result.get("doc", {}).get("warnings"):
        for w in result["doc"]["warnings"]:
            print(f"  ! {w}")
    if result.get("errors"):
        for e in result["errors"]:
            print(f"  ! {e['module']} 模块降级：{e['error']}")
    print("-" * 58)


def _apply_llm_flags(cfg, args) -> None:
    """--llm-subject 只开论元归位；--no-llm 连摘要一起关掉。"""
    if getattr(args, "no_llm", False):
        cfg.llm.enabled = False
        cfg.llm.subject_resolve = False
    if getattr(args, "llm_subject", False):
        cfg.llm.subject_resolve = True
    if getattr(args, "llm_auto", False):
        # 按需：抽样探测规则与大模型的一致率，低于阈值才全量归位
        cfg.llm.subject_resolve = True
        cfg.llm.subject_auto = True
    # 注意：这里刻意不动 cfg.llm.enabled —— 它是"是否用大模型写摘要"的总闸。
    # 归位走自己的 subject_resolve 开关，否则开个归位会把摘要的 token 也一起付了。


def cmd_report(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    if args.no_inline:
        cfg.inline_assets = False
    _apply_llm_flags(cfg, args)
    try:
        _model, result = analyze_file(args.file, cfg)
    except ExtractError as exc:
        print(f"解析失败：{exc.message}")
        if exc.hint:
            print(f"建议：{exc.hint}")
        return 2
    out = render_report(result, cfg, args.output)
    _print_result(result)
    print(f"报告已生成：{out}")
    return 0


def cmd_json(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    _apply_llm_flags(cfg, args)
    try:
        _model, result = analyze_file(args.file, cfg)
    except ExtractError as exc:
        print(f"解析失败：{exc.message}")
        return 2
    target = Path(args.output) if args.output else cfg.output_dir / f"{Path(args.file).stem}-data.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    _print_result(result)
    print(f"数据已导出：{target}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="docviz", description="本地文档可视化分析工具")
    parser.add_argument("--config", default=None, help="config.json 路径")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("report", help="生成 HTML 可视化报告")
    p1.add_argument("file", help="PDF / DOCX / MD 文件路径")
    p1.add_argument("-o", "--output", default=None, help="输出 HTML 路径")
    p1.add_argument("--no-inline", action="store_true", help="不内联图表库（需配合 Web 服务使用）")
    p1.add_argument("--llm-subject", action="store_true", help="开启大模型论元归位增强")
    p1.add_argument("--llm-auto", action="store_true",
                    help="按需归位：规则主体缺失率超阈值才调大模型（规整文档自动跳过）")
    p1.add_argument("--no-llm", action="store_true", help="关闭所有大模型调用（纯规则）")
    p1.set_defaults(func=cmd_report)

    p2 = sub.add_parser("json", help="导出分析结果 JSON")
    p2.add_argument("file", help="PDF / DOCX / MD 文件路径")
    p2.add_argument("-o", "--output", default=None, help="输出 JSON 路径")
    p2.add_argument("--llm-subject", action="store_true", help="开启大模型论元归位增强")
    p2.add_argument("--llm-auto", action="store_true",
                    help="按需归位：规则主体缺失率超阈值才调大模型（规整文档自动跳过）")
    p2.add_argument("--no-llm", action="store_true", help="关闭所有大模型调用（纯规则）")
    p2.set_defaults(func=cmd_json)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
