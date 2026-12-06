"""报告渲染：Jinja2 模板 + 内联数据/图表库，产出可独立打开的单文件 HTML。"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from ..config import Config

TEMPLATE_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"
VENDOR_DIR = STATIC_DIR / "vendor"
_SAFE_NAME = re.compile(r'[\\/:*?"<>|\n\r\t]')


def _node_bin() -> str | None:
    for cand in ("node", "node.exe"):
        found = shutil.which(cand)
        if found:
            return found
    for cand in (
        r"C:\Users\冷浩楠\.workbuddy-ai\binaries\node\versions\22.22.2-6\node.exe",
        r"C:\Users\冷浩楠\.workbuddy-ai\binaries\node\versions\24.15.0\node.exe",
    ):
        if Path(cand).exists():
            return cand
    return None


def check_js_syntax(js: str) -> str | None:
    """用 node --check 校验内联脚本；返回错误信息（None 表示通过/无法校验）。"""
    node = _node_bin()
    if not node:
        return None
    tmpdir = Path(tempfile.gettempdir())
    f = tmpdir / "_docviz_js_check.js"
    f.write_text(js, encoding="utf-8")
    try:
        r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True, timeout=30)
    except Exception:
        return None
    if r.returncode != 0:
        return (r.stderr or "语法错误").strip()[:400]
    return None


def _safe_js(text: str) -> str:
    """避免内容里的 </script> 提前闭合脚本块。"""
    return text.replace("</script", "<\\/script")


def _vendor(name: str) -> str:
    path = VENDOR_DIR / name
    if not path.exists():
        return ""
    return _safe_js(path.read_text(encoding="utf-8"))


def safe_filename(name: str) -> str:
    name = _SAFE_NAME.sub("_", name).strip().strip(".")
    return (name or "docviz")[:80]


def render_report(
    result: dict,
    cfg: Config | None = None,
    output_path: str | Path | None = None,
    report_options: dict | None = None,
) -> Path:
    """Render a standalone HTML report.

    ``report_options`` is optional per-request customization (modules / theme /
    density). It is never written back into ``cfg``. When omitted, the legacy
    full report is produced.
    """
    from .options import default_options, options_for_template, parse_report_options

    cfg = cfg or Config.load()
    # Prefer explicit arg; else accept a copy already stamped on the result dict
    # by the web layer (keeps CLI / callers that only pass result working).
    raw_opts = report_options
    if raw_opts is None and isinstance(result.get("report_options"), dict):
        raw_opts = result.get("report_options")
    try:
        opts = parse_report_options(raw_opts, strict_empty=False) if raw_opts is not None else default_options()
    except Exception:
        opts = default_options()
    # Stamp a sanitized copy onto the result payload (also embedded as DATA).
    result = dict(result)
    result["report_options"] = opts
    ropts = options_for_template(opts)

    env = Environment(loader=FileSystemLoader(str(TEMPLATE_DIR)), autoescape=True)
    template = env.get_template("report.html.j2")

    # 渲染脚本作为静态文件引入，不经模板引擎，避免 {{ }} / 括号被误改
    render_js = _safe_js((STATIC_DIR / "report.js").read_text(encoding="utf-8"))
    err = check_js_syntax(render_js)
    if err:
        raise RuntimeError(f"报告渲染脚本存在语法错误，已中止生成：\n{err}")

    if output_path:
        out = Path(output_path)
    else:
        # 用到毫秒，避免同一秒内不同 report_options / 并发上传互相覆盖。
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:19]  # YYYYMMDD-HHMMSS-mmm
        base = safe_filename(Path(result.get("doc", {}).get("name", "docviz")).stem)
        out = cfg.output_dir / f"{base}-分析报告-{stamp}.html"
        if out.exists():
            for n in range(2, 100):
                cand = cfg.output_dir / f"{base}-分析报告-{stamp}-{n:02d}.html"
                if not cand.exists():
                    out = cand
                    break
    out.parent.mkdir(parents=True, exist_ok=True)

    data_json = _safe_js(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    html = template.render(
        result=result,
        data_json=data_json,
        render_js=render_js,
        echarts_js=_vendor("echarts.min.js") if cfg.inline_assets else "",
        ropts=ropts,
        report_filename=out.name,
    )

    # 兜底：模板变量一旦没注入（如旧进程配新模板），Jinja2 会静默渲染成空串，
    # 产物就是"结构完整但图表全空"的报告，必须拦住。
    if "renderAll()" not in html or "renderWordCloud" not in html:
        raise RuntimeError(
            "报告渲染脚本未正确注入（模板与代码版本可能不一致），已中止生成。"
        )

    out.write_text(html, encoding="utf-8")
    # Sidecar for report workbench (/demo?report=...); never includes API keys.
    try:
        side = out.with_name(out.stem + "-data.json")
        side.write_text(
            json.dumps(result, ensure_ascii=False, default=str),
            encoding="utf-8",
        )
    except Exception:
        pass
    return out
