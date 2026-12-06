"""Web 服务：上传页、分析接口、报告预览与下载。"""

from __future__ import annotations

import copy
import json
import shutil
import tempfile
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from ..config import Config
from ..extractors.base import ExtractError
from ..pipeline import analyze
from ..report.builder import render_report, safe_filename
from ..report.options import ReportOptionsError, parse_report_options
from .. import extractors as _extractors  # noqa: F401  确保提取器已注册

WEB_DIR = Path(__file__).parent
STATIC_DIR = Path(__file__).parent.parent / "report" / "static"

_ALLOWED = {".pdf", ".docx", ".xlsx", ".xlsm", ".csv", ".tsv",
            ".md", ".markdown", ".mdown"}
_TOKENS: dict[str, tuple[Path, dict]] = {}
_BY_REPORT: dict[str, str] = {}  # report html filename -> token


def create_app(cfg: Config | None = None) -> FastAPI:
    cfg = cfg or Config.load()
    cfg.output_dir.mkdir(parents=True, exist_ok=True)
    app = FastAPI(title="DOCVIZ", docs_url="/api/docs")
    app.state.cfg = cfg
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    def index():
        return (WEB_DIR / "index.html").read_text(encoding="utf-8")

    @app.get("/demo", response_class=HTMLResponse)
    def demo():
        """沙盒交互演示页：纯前端示例，不触发分析或模型调用。"""
        path = WEB_DIR / "demo.html"
        if not path.exists():
            raise HTTPException(status_code=404, detail="demo.html missing")
        return path.read_text(encoding="utf-8")

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": "0.1.0"}

    @app.get("/api/config")
    def api_config():
        # 网页开关判断的是"有没有配好凭据"，不是配置文件里的开关值。
        # 否则 config.json 里 subject_resolve=false 会让网页上这两档永远是灰的。
        configured = bool(cfg.llm.base_url and cfg.llm.api_key and cfg.llm.model)
        return {
            "max_upload_mb": cfg.max_upload_mb,
            # 保留旧字段名，避免外部调用方（脚本/收藏的页面）取不到值
            "llm_enabled": cfg.llm.enabled,
            # **`auto_llm`：这次分析会不会自动用模型。**
            # `llm_enabled` 只是"摘要润色"的开关，而抽取 / 表格结构 / 文档画像
            # 的开关是独立的，且默认开。只报 `llm_enabled=false` 会让用户
            # 以为"没用模型"，而实际上每个文档都调了 2-4 次。
            "auto_llm": bool(cfg.llm.extract_ready or cfg.llm.table_ready
                             or cfg.llm.profile_ready),
            "llm_ready": configured,
            "subject_ready": configured,
            "narration_ready": configured,
            "llm_model": cfg.llm.model or "",
            "llm_base_url": cfg.llm.base_url or "",
            "narration_default": cfg.narration,
            "subject_max_slots": cfg.llm.subject_max_slots,
            # 网页开关的**初始状态**。以前前端硬编码 llmOn=false，于是 config.json
            # 里把抽取通道打开也没用 —— 前端一上传就传 llm_mode=off 把它覆盖掉。
            # 现在由配置决定初始值，用户仍可在页面上手动关掉。
            "llm_default_on": bool(cfg.llm.extract_resolve or cfg.llm.subject_resolve),
            # 档位看的是**抽取**开关，不是摘要开关：`full` = 事实抽取 + 归位（主导），
            # `subject` = 只做论元归位（补漏）。之前这里用 `cfg.llm.enabled and
            # narration == "llm"` 判，而 enabled 是"要不要写摘要"，两件事不相干 ——
            # config.json 里 extract_resolve 打开后页面仍显示"归位"档，用户看到的
            # 档位和实际跑的通道不一致。
            "llm_default_level": ("full" if cfg.llm.extract_resolve else "subject"),
        }

    @app.post("/api/analyze_batch")
    async def api_analyze_batch(files: list[UploadFile] = File(...),
                                llm_mode: str = Form("off")):
        """多文件合并：把同一批名单（如教育部 6 份 PDF）合成一份全景报告。

        **列结构不一样时不能硬并** —— 5 列的表并进 7 列，学科列会全空、
        学科分布直接被稀释。这里复用 `tools/merge_docs.py` 的逻辑：
        按列签名分组，各组独立统计。
        """
        import sys as _sys
        import uuid as _uuid
        from pathlib import Path as _P

        started = time.perf_counter()
        if len(files) < 2:
            return {"ok": False, "message": "多文件合并至少需要 2 个文件"}
        if len(files) > 20:
            return {"ok": False, "message": "一次最多 20 个文件（更多请用命令行）"}
        for f in files:
            if _P(f.filename or "").suffix.lower() not in _ALLOWED:
                return {"ok": False,
                        "message": f"不支持的文件类型：{f.filename}"}

        run_cfg = copy.deepcopy(cfg)
        # 合并走的是同一套开关语义（见 api_analyze）：off 一次模型都不发，
        # subject/full 才开抽取通道。名单合并最吃这一档的是
        # 「学校 → 省份」的补表（`expand_univ_table`），纯规则时只能报覆盖率。
        mode = (llm_mode or "off").strip().lower()
        if mode not in ("off", "subject", "full"):
            mode = "off"
        run_cfg.llm.extract_resolve = mode in ("subject", "full")
        run_cfg.llm.subject_resolve = False
        run_cfg.llm.subject_auto = False
        run_cfg.llm.enabled = mode == "full"
        run_cfg.narration = "llm" if mode == "full" else "rule"
        run_cfg.llm_audit = {}
        run_dir = _P(cfg.output_dir) / "_upload" / _uuid.uuid4().hex[:8]
        run_dir.mkdir(parents=True, exist_ok=True)
        paths: list[str] = []
        for f in files:
            dst = run_dir / (f.filename or "doc")
            dst.write_bytes(await f.read())
            paths.append(str(dst))

        tools_dir = _P(__file__).resolve().parents[2] / "tools"
        if str(tools_dir) not in _sys.path:
            _sys.path.insert(0, str(tools_dir))
        from merge_docs import merge, render             # noqa: E402
        from docviz.analyzers.roster_insight import (     # noqa: E402
            build_roster_insights,
        )

        try:
            data = merge(paths, run_cfg)
        except Exception as exc:
            return {"ok": False,
                    "message": f"合并失败：{type(exc).__name__}: {exc}"[:200]}
        if not data["groups"]:
            return {"ok": False, "message": "没有从这些文件里读到表格"}

        # 主组（行数最多、且带学科列）出洞察；其余组只在回执里报数，
        # 不硬塞进同一份结论 —— 列结构不同，混在一起算出来的分布是错的。
        main = data["groups"][0]
        try:
            ins = build_roster_insights(None, [main["rs"]], cfg=run_cfg)
        except Exception:
            ins = {}          # 洞察是加分项，失败也要把表格结论给出去
        # 文件名用第一个文件的 stem，用户下载后认得出是哪批；
        # 后缀加 4 位随机码，避免同名批次互相覆盖。
        stem = safe_filename(_P(files[0].filename or "合并").stem)[:24]
        out = _P(cfg.output_dir) / (
            f"{stem}等{len(files)}份-合并分析-{_uuid.uuid4().hex[:4]}.html")
        render(data, ins, out, f"{len(files)} 份文档合并分析")
        return {"ok": True,
                "report_url": f"/report/{out.name}",
                "download_url": f"/download/{out.name}",
                "elapsed": round(time.perf_counter() - started, 2),
                "llm_mode": mode,
                "files": len(files),
                "names": [f.filename for f in files],
                "rows": data["total"],
                "groups": len(data["groups"]),
                "main_columns": list(main["columns"]),
                "other_rows": data["total"] - len(main["rs"].rows)}

    @app.post("/api/analyze")
    async def api_analyze(file: UploadFile = File(...), llm_mode: str = Form("off"),
                          report_options: str = Form("")):
        """llm_mode 是网页上的"大模型增强"开关，只影响本次请求，不改配置文件。

        off     纯规则，一次模型请求都不发（默认）
        subject 论元归位：只把"这个数在说谁"交给模型，数值定位仍走规则
        full    归位 + 结论润色：再把每张图下面那句话交给模型写通顺
        """
        mode = (llm_mode or "off").strip().lower()
        if mode not in ("off", "subject", "full"):
            mode = "off"
        # 深拷贝一份配置，避免同一个进程里多个请求互相污染开关状态
        run_cfg = copy.deepcopy(cfg)
        # 网页上开了增强，就同时开"抽取"通道：它补的是规则压根没抽到的数
        # （`4～6℃`、`下降1.8%`、`10～18毫米`）。实测两个通道一起开，
        # 召回 0.86~0.96 → 0.97~1.00，主体精确率也最高，所以不单独做成第三档。
        run_cfg.llm.extract_resolve = mode in ("subject", "full")
        # 归位通道只在抽取关闭时才用。抽取通道现在会带着上下文给出主体
        # （见 llm_extract._USER_CTX），再跑一遍归位是同一件事做两遍 ——
        # 请求数直接翻倍，主体答案却不会变。
        run_cfg.llm.subject_resolve = (mode in ("subject", "full")
                                       and not run_cfg.llm.extract_resolve)
        run_cfg.llm.subject_auto = False        # 网页上选了就是明确要，不再做抽样探测
        run_cfg.llm.enabled = mode == "full"    # 摘要与润色共用这个总开关
        run_cfg.narration = "llm" if mode == "full" else "rule"
        run_cfg.llm_audit = {}                  # 归位/抽取模块往这里写计数，供回执用

        # 报告定制：只影响本请求的渲染，不改共享 cfg / 不改数值分析。
        try:
            ropts = parse_report_options(report_options or None, strict_empty=True)
        except ReportOptionsError as exc:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "message": str(exc),
                         "hint": "请至少选择一个内容模块，或省略 report_options 使用默认全量报告"},
            )

        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in _ALLOWED:
            raise HTTPException(
                status_code=400,
                detail={
                    "ok": False,
                    "message": f"不支持的文件类型：{suffix or '未知'}",
                    "hint": "目前支持 PDF(.pdf)、Word(.docx)、Excel(.xlsx)、CSV(.csv)、Markdown(.md)",
                },
            )
        tmp_dir = Path(tempfile.mkdtemp(prefix="docviz-"))
        tmp_path = tmp_dir / safe_filename(file.filename or "upload")
        try:
            max_bytes = cfg.max_upload_mb * 1024 * 1024
            written = 0
            with tmp_path.open("wb") as f:
                while True:
                    chunk = await file.read(1024 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > max_bytes:
                        raise HTTPException(
                            status_code=400,
                            detail={
                                "ok": False,
                                "message": f"文件超过 {cfg.max_upload_mb} MB 上限",
                                "hint": "请拆分文档，或修改 config.json 的 max_upload_mb",
                            },
                        )
                    f.write(chunk)
            started = time.perf_counter()
            from ..extractors import extract_file

            model = extract_file(tmp_path, run_cfg)
            result = analyze(model, run_cfg)
            # 管线已经把回执算好（CLI 与网页同源），这里只对齐档位名
            audit = result.get("llm_audit") or {}
            audit["mode"] = mode
            audit["used"] = bool(audit.get("requests") or audit.get("cache_hits")
                                 or audit.get("narration_applied"))
            result["llm_audit"] = audit
            result["report_options"] = ropts
            out = render_report(result, run_cfg, report_options=ropts)
            token = uuid.uuid4().hex[:12]
            _TOKENS[token] = (out, result)
            _BY_REPORT[out.name] = token
            elapsed = round(time.perf_counter() - started, 2)
            return {
                "ok": True,
                "token": token,
                "llm_mode": mode,
                "llm_audit": audit,
                "report_options": ropts,
                "report_url": f"/report/{out.name}",
                "download_url": f"/download/{out.name}",
                "workbench_url": f"/demo?token={token}",
                "elapsed": elapsed,
                "result": result,
            }
        except ExtractError as exc:
            return JSONResponse(status_code=400, content={"ok": False, **exc.to_dict()})
        except HTTPException:
            raise
        except Exception as exc:
            return JSONResponse(
                status_code=500,
                content={"ok": False, "message": f"分析过程出错：{exc}", "hint": "请查看服务端日志"},
            )
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    @app.get("/report/{name}", response_class=HTMLResponse)
    def report(name: str):
        path = cfg.output_dir / Path(name).name
        if not path.exists():
            raise HTTPException(status_code=404, detail="报告不存在")
        return path.read_text(encoding="utf-8")

    @app.get("/download/{name}")
    def download(name: str):
        path = cfg.output_dir / Path(name).name
        if not path.exists():
            raise HTTPException(status_code=404, detail="报告不存在")
        return FileResponse(
            path,
            media_type="text/html",
            filename=f"{Path(name).stem}.html",
        )

    def _load_result_for_workbench(token: str | None = None,
                                   report: str | None = None) -> tuple[dict, dict]:
        """Resolve analyze result for workbench: memory token, then sidecar JSON."""
        meta: dict = {"mode": "real"}
        if token:
            item = _TOKENS.get(token)
            if item:
                path, result = item
                meta.update({"token": token, "report": path.name, "source": "memory"})
                return result, meta
        name = Path(report or "").name if report else ""
        if name:
            # memory via filename index
            tok = _BY_REPORT.get(name)
            if tok and tok in _TOKENS:
                path, result = _TOKENS[tok]
                meta.update({"token": tok, "report": path.name, "source": "memory"})
                return result, meta
            # sidecar next to HTML
            stem = Path(name).stem
            if stem.endswith("-data"):
                side = cfg.output_dir / f"{stem}.json"
            else:
                side = cfg.output_dir / f"{stem}-data.json"
            html = cfg.output_dir / name
            if not side.exists() and html.exists() and name.endswith(".html"):
                side = cfg.output_dir / f"{html.stem}-data.json"
            if side.exists():
                result = json.loads(side.read_text(encoding="utf-8"))
                meta.update({"report": name or side.name, "source": "sidecar",
                             "sidecar": side.name})
                return result, meta
        raise HTTPException(status_code=404, detail="工作台数据不存在或已过期（请重新分析，或确认报告旁有 -data.json）")

    @app.get("/api/data/{token}")
    def api_data(token: str):
        item = _TOKENS.get(token)
        if not item:
            # fall back to workbench resolver (token may be stale but sidecar exists via index)
            try:
                result, meta = _load_result_for_workbench(token=token)
                return JSONResponse(content=json.loads(json.dumps(result, ensure_ascii=False, default=str)))
            except HTTPException:
                raise HTTPException(status_code=404, detail="数据已过期或不存在")
        _path, result = item
        return JSONResponse(
            content=json.loads(json.dumps(result, ensure_ascii=False, default=str))
        )

    @app.get("/api/workbench")
    def api_workbench(token: str | None = None, report: str | None = None):
        """Structured analyze result for /demo workbench (real report mode)."""
        if not token and not report:
            raise HTTPException(status_code=400, detail="需要 token 或 report 参数")
        result, meta = _load_result_for_workbench(token=token, report=report)
        payload = {
            "ok": True,
            "mode": "real",
            **meta,
            "result": json.loads(json.dumps(result, ensure_ascii=False, default=str)),
        }
        return JSONResponse(content=payload)

    return app
