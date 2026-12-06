"""Web 服务：上传页、分析接口、报告预览与下载。"""

from __future__ import annotations

import asyncio
import copy
import json
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from ..config import Config, apply_llm_request, public_llm_presets
from ..report.roster_templates import llm_parse, public_roster_templates, rules_parse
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
_JOBS: dict[str, dict] = {}
_JOBS_LOCK = threading.Lock()


def llm_credentials_ready(llm) -> bool:
    """接口地址、密钥和模型名是否齐全（不看各功能开关）。"""
    prop = getattr(llm, "credentials_ready", None)
    if isinstance(prop, bool):
        return prop
    return bool(
        str(getattr(llm, "base_url", "") or "").strip()
        and str(getattr(llm, "api_key", "") or "").strip()
        and str(getattr(llm, "model", "") or "").strip()
    )


def _truthy_flag(value) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def apply_llm_mode_switches(run_cfg: Config, mode: str) -> None:
    """把产品档位映射到本次请求的抽取 / 归位 / 润色开关。"""
    run_cfg.llm.extract_resolve = mode in ("subject", "full")
    run_cfg.llm.subject_resolve = (
        mode in ("subject", "full") and not run_cfg.llm.extract_resolve
    )
    run_cfg.llm.subject_auto = False
    run_cfg.llm.enabled = mode == "full"
    run_cfg.narration = "llm" if mode == "full" else "rule"
    run_cfg.llm_audit = {}


def resolve_web_llm_mode(mode: str, allow_rule_only, run_cfg: Config):
    """解析网页上传的 llm_mode。

    产品决策：大模型语言分析是必选项。网页上的 off / subject 在已配置模型时
    升级为 full；没有可用模型时返回阻断错误，而不是静默退化成空的纯规则报告。
    只有内部测试旗标 allow_rule_only=1/true/yes/on 才允许 off（不在产品界面露出）。
    """
    requested = (mode or "full").strip().lower()
    if requested not in ("off", "subject", "full"):
        requested = "full"
    escape = _truthy_flag(allow_rule_only)
    ready = llm_credentials_ready(run_cfg.llm)
    if escape:
        chosen = requested
    else:
        if not ready:
            return "full", {
                "ok": False,
                "message": "本次分析必须使用大模型语言分析，但当前没有可用的模型配置。",
                "hint": "请在页面填写自定义接口地址和 API Key，或在项目根目录 config.json 中配置 llm.base_url / api_key / model 后重启服务。名单分析不能再使用纯规则模式。",
                "code": "llm_required",
            }
        chosen = "full"
    apply_llm_mode_switches(run_cfg, chosen)
    return chosen, None



def _register_job() -> str:
    job_id = uuid.uuid4().hex
    now = time.time()
    job = {
        "id": job_id,
        "status": "queued",
        "stage": "queued",
        "label": "已受理，等待解析",
        "detail": "",
        "percent": 2,
        "created": now,
        "updated": now,
        "payload": None,
        "message": "",
        "hint": "",
    }
    with _JOBS_LOCK:
        stale = [k for k, v in _JOBS.items() if now - float(v.get("created") or now) > 6 * 3600]
        for k in stale:
            _JOBS.pop(k, None)
        if len(_JOBS) > 24:
            oldest = sorted(_JOBS.items(), key=lambda kv: kv[1].get("created") or 0)
            for k, _ in oldest[: max(0, len(_JOBS) - 24)]:
                if k not in stale:
                    _JOBS.pop(k, None)
        _JOBS[job_id] = job
    return job_id


def _update_job(job_id: str, **fields) -> None:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        job.update(fields)
        job["updated"] = time.time()


def _job_view(job: dict) -> dict:
    base = {
        "ok": job.get("status") != "error",
        "async": True,
        "job_id": job.get("id"),
        "status": job.get("status") or "queued",
        "stage": job.get("stage") or "",
        "label": job.get("label") or "",
        "detail": job.get("detail") or "",
        "percent": int(job.get("percent") or 0),
    }
    if job.get("status") == "done":
        payload = dict(job.get("payload") or {})
        payload.update(base)
        payload["ok"] = True
        return payload
    if job.get("status") == "error":
        base["message"] = job.get("message") or "分析失败"
        base["hint"] = job.get("hint") or ""
        return base
    return base


def _analyze_to_payload(tmp_path: Path, run_cfg: Config, mode: str, ropts: dict,
                        progress=None) -> dict:
    started = time.perf_counter()
    from ..extractors import extract_file

    if callable(progress):
        progress({"stage": "parse", "label": "解析文档", "percent": 8,
                  "detail": tmp_path.name})
    model = extract_file(tmp_path, run_cfg)
    result = analyze(model, run_cfg, report_options=ropts, progress=progress)
    audit = result.get("llm_audit") or {}
    audit["mode"] = mode
    llm_block = result.get("llm") or {}
    if not audit.get("error") and llm_block.get("reason"):
        audit["error"] = str(llm_block.get("reason"))[:240]
        audit.setdefault("summary_error", audit["error"])
    audit["used"] = bool(
        audit.get("requests") or audit.get("cache_hits")
        or audit.get("narration_applied")
        or audit.get("extract_requests") or audit.get("llm_calls")
        or audit.get("summary_ok") or audit.get("extract_cache_hits"))
    result["llm_audit"] = audit
    result["report_options"] = ropts
    if callable(progress):
        progress({"stage": "write", "label": "写出报告", "percent": 92})
    out = render_report(result, run_cfg, report_options=ropts)
    token = uuid.uuid4().hex[:12]
    _TOKENS[token] = (out, result)
    _BY_REPORT[out.name] = token
    elapsed = round(time.perf_counter() - started, 2)
    return {
        "ok": True,
        "token": token,
        "llm_mode": mode,
        "llm_preset": "",
        "llm_model": run_cfg.llm.model or "",
        "llm_audit": audit,
        "report_options": ropts,
        "report_url": f"/report/{out.name}",
        "download_url": f"/download/{out.name}",
        "workbench_url": f"/demo?token={token}",
        "elapsed": elapsed,
        "result": result,
    }


def _run_analyze_job(job_id: str, tmp_path: Path, tmp_dir: Path, run_cfg: Config,
                     mode: str, ropts: dict, llm_preset: str) -> None:
    def progress(info):
        data = dict(info or {})
        _update_job(
            job_id,
            status="running",
            stage=data.get("stage") or "analyze",
            label=data.get("label") or "分析中",
            detail=data.get("detail") or "",
            percent=int(data.get("percent") or 0),
        )

    _update_job(job_id, status="running", stage="parse", label="解析文档", percent=6)
    try:
        payload = _analyze_to_payload(tmp_path, run_cfg, mode, ropts, progress=progress)
        payload["llm_preset"] = (llm_preset or "").strip()
        _update_job(
            job_id, status="done", stage="done", label="已完成", percent=100,
            payload=payload, message="", hint="",
        )
    except ExtractError as exc:
        info = exc.to_dict()
        _update_job(
            job_id, status="error", stage="error", label="已中断", percent=100,
            message=info.get("message") or "解析失败",
            hint=info.get("hint") or "",
        )
    except Exception as exc:
        _update_job(
            job_id, status="error", stage="error", label="已中断", percent=100,
            message=f"分析过程出错：{exc}",
            hint="请查看服务端日志",
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _apply_batch_insights(ins, main_rs, ropts):
    from docviz.report.roster_templates import emphasize_roster
    from docviz.analyzers.roster_insight import attach_reader_focus

    if not isinstance(ins, dict):
        ins = {}
    try:
        ins = emphasize_roster(ins, (ropts or {}).get("scenario") or {})
    except Exception:
        pass
    try:
        brief = str(
            (ropts or {}).get("user_brief")
            or ((ropts or {}).get("scenario") or {}).get("requirements")
            or ""
        ).strip()
        ins = attach_reader_focus(
            ins, [main_rs], brief,
            column_map=(ropts or {}).get("column_map") or None,
        )
    except Exception:
        pass
    return ins


def _batch_to_payload(paths, names, run_cfg, mode, ropts, llm_preset, progress=None):
    import sys as _sys
    import uuid as _uuid
    from pathlib import Path as _P

    started = time.perf_counter()
    if callable(progress):
        progress({"stage": "parse", "label": "解析并合并文档", "percent": 12})
    tools_dir = _P(__file__).resolve().parents[2] / "tools"
    if str(tools_dir) not in _sys.path:
        _sys.path.insert(0, str(tools_dir))
    from merge_docs import merge, render             # noqa: E402
    from docviz.analyzers.roster_insight import build_roster_insights  # noqa: E402

    try:
        data = merge(paths, run_cfg)
    except Exception as exc:
        return {"ok": False, "message": f"合并失败：{type(exc).__name__}: {exc}"[:200]}
    if not data["groups"]:
        return {"ok": False, "message": "没有从这些文件里读到表格"}
    if callable(progress):
        progress({"stage": "roster", "label": "计算名单结构", "percent": 70})
    main = data["groups"][0]
    try:
        ins = build_roster_insights(
            None, [main["rs"]], cfg=run_cfg,
            intent=(ropts or {}).get("roster_intent", None),
            column_map=(ropts or {}).get("column_map") or None,
        )
    except Exception:
        ins = {}
    ins = _apply_batch_insights(ins, main["rs"], ropts or {})
    stem = safe_filename(_P((names[0] if names else "合并") or "合并").stem)[:24]
    out = _P(run_cfg.output_dir) / (
        f"{stem}等{len(paths)}份-合并分析-{_uuid.uuid4().hex[:4]}.html")
    if callable(progress):
        progress({"stage": "write", "label": "写出合并报告", "percent": 92})
    render(data, ins, out, f"{len(paths)} 份文档合并分析")
    overview = ""
    try:
        from docviz.report.roster_templates import roster_overview
        if ins:
            overview = roster_overview(ins)
    except Exception:
        overview = ""
    return {
        "ok": True,
        "report_url": f"/report/{out.name}",
        "download_url": f"/download/{out.name}",
        "elapsed": round(time.perf_counter() - started, 2),
        "llm_mode": mode,
        "llm_preset": (llm_preset or "").strip(),
        "files": len(paths),
        "names": list(names),
        "rows": data["total"],
        "groups": len(data["groups"]),
        "main_columns": list(main["columns"]),
        "other_rows": data["total"] - len(main["rs"].rows),
        "report_options": ropts or {},
        "brief_applied": list((ropts or {}).get("brief_applied") or []),
        "requirements": str((ropts or {}).get("user_brief") or ""),
        "overview": overview,
    }


def _run_batch_job(job_id: str, paths: list, names: list, run_cfg: Config,
                   mode: str, ropts: dict, llm_preset: str) -> None:
    def progress(info):
        data = dict(info or {})
        _update_job(
            job_id,
            status="running",
            stage=data.get("stage") or "analyze",
            label=data.get("label") or "合并分析中",
            detail=data.get("detail") or "",
            percent=int(data.get("percent") or 0),
        )

    _update_job(job_id, status="running", stage="parse", label="解析并合并文档", percent=8)
    try:
        payload = _batch_to_payload(
            paths, names, run_cfg, mode, ropts, llm_preset, progress=progress,
        )
        if not payload.get("ok"):
            _update_job(
                job_id, status="error", stage="error", label="已中断", percent=100,
                message=payload.get("message") or "合并失败",
                hint=payload.get("hint") or "",
            )
            return
        _update_job(
            job_id, status="done", stage="done", label="已完成", percent=100,
            payload=payload, message="", hint="",
        )
    except Exception as exc:
        _update_job(
            job_id, status="error", stage="error", label="已中断", percent=100,
            message=f"合并失败：{type(exc).__name__}: {exc}"[:200],
            hint="请查看服务端日志",
        )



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
        configured = llm_credentials_ready(cfg.llm)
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
            # 产品决策：大模型语言分析是必选项。网页默认且只走 full，
            # 不再把「纯规则 / 关闭大模型」作为正常选项返回给前端。
            "llm_required": True,
            "llm_default_on": True,
            "llm_default_level": "full",
            "llm_presets": public_llm_presets(cfg),
            "roster_templates": public_roster_templates(),
        }

    @app.post("/api/roster_template_parse")
    async def api_roster_template_parse(request: Request):
        """把一句自由文本收成名单轴和列名。模型失败或档位为 off 时走规则。"""
        ctype = (request.headers.get("content-type") or "").lower()
        llm_preset = ""
        llm_mode = ""
        text = ""
        if "application/json" in ctype:
            try:
                body = await request.json()
            except Exception:
                body = {}
            if not isinstance(body, dict):
                body = {}
            text = str(body.get("text") or "")
            llm_preset = str(body.get("llm_preset") or "")
            llm_mode = str(body.get("llm_mode") or "")
        else:
            form = await request.form()
            text = str(form.get("text") or "")
            llm_preset = str(form.get("llm_preset") or "")
            llm_mode = str(form.get("llm_mode") or "")
        if len(text.strip()) > 1000:
            return JSONResponse(status_code=400, content={
                "ok": False, "message": "描述最多 1000 字"})
        mode = (llm_mode or "").strip().lower()
        run_cfg = copy.deepcopy(cfg)
        if llm_preset.strip():
            err = apply_llm_request(run_cfg, llm_preset, "")
            if err:
                return JSONResponse(status_code=400, content={"ok": False, "message": err})
        use_llm = mode != "off" and bool(
            run_cfg.llm.base_url and run_cfg.llm.api_key and run_cfg.llm.model)
        if use_llm:
            parsed = llm_parse(text, run_cfg)
            if parsed:
                return parsed
        return rules_parse(text)

    @app.post("/api/analyze_batch")
    async def api_analyze_batch(files: list[UploadFile] = File(...),
                                llm_mode: str = Form("full"),
                                llm_preset: str = Form(""),
                                llm_model: str = Form(""),
                                llm_base_url: str = Form(""),
                                llm_api_key: str = Form(""),
                                allow_rule_only: str = Form(""),
                                report_options: str = Form(""),
                                requirements: str = Form(""),
                                async_job: str = Form("")):
        """多文件合并：把同一批名单（如教育部 6 份 PDF）合成一份全景报告。

        与单文件分析一样接受场景 / 生成要求；重计算放到后台线程，避免堵死 /api/health。
        """
        import uuid as _uuid
        from pathlib import Path as _P

        if len(files) < 2:
            return {"ok": False, "message": "多文件合并至少需要 2 个文件"}
        if len(files) > 20:
            return {"ok": False, "message": "一次最多 20 个文件（更多请用命令行）"}
        for f in files:
            if _P(f.filename or "").suffix.lower() not in _ALLOWED:
                return {"ok": False,
                        "message": f"不支持的文件类型：{f.filename}"}

        run_cfg = copy.deepcopy(cfg)
        preset_err = apply_llm_request(run_cfg, llm_preset, llm_model, llm_base_url, llm_api_key)
        if preset_err:
            return JSONResponse(status_code=400, content={"ok": False, "message": preset_err})
        mode, mode_err = resolve_web_llm_mode(llm_mode, allow_rule_only, run_cfg)
        if mode_err:
            return JSONResponse(status_code=400, content=mode_err)

        try:
            ropts = parse_report_options(report_options or None, strict_empty=True)
        except ReportOptionsError as exc:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "message": str(exc),
                         "hint": "请至少选择一个内容模块，或省略 report_options 使用默认全量报告"},
            )
        from ..report.briefs import apply_brief
        try:
            ropts = apply_brief(ropts, requirements)
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"ok": False, "message": str(exc)})

        run_dir = _P(cfg.output_dir) / "_upload" / _uuid.uuid4().hex[:8]
        run_dir.mkdir(parents=True, exist_ok=True)
        paths: list[str] = []
        names: list[str] = []
        for f in files:
            dst = run_dir / (f.filename or "doc")
            dst.write_bytes(await f.read())
            paths.append(str(dst))
            names.append(f.filename or dst.name)

        if _truthy_flag(async_job):
            job_id = _register_job()
            thread = threading.Thread(
                target=_run_batch_job,
                args=(job_id, paths, names, run_cfg, mode, ropts, llm_preset),
                daemon=True,
            )
            thread.start()
            return {
                "ok": True,
                "async": True,
                "job_id": job_id,
                "status": "queued",
                "stage": "queued",
                "label": "已受理，等待合并解析",
                "percent": 2,
            }

        payload = await asyncio.to_thread(
            _batch_to_payload, paths, names, run_cfg, mode, ropts, llm_preset,
        )
        if not payload.get("ok"):
            return payload
        return payload

    @app.get("/api/analyze/status/{job_id}")
    def api_analyze_status(job_id: str):
        with _JOBS_LOCK:
            job = _JOBS.get(job_id)
        if not job:
            return JSONResponse(
                status_code=404,
                content={"ok": False, "message": "任务不存在或服务已重启", "code": "job_missing"},
            )
        return _job_view(job)

    @app.post("/api/analyze")
    async def api_analyze(file: UploadFile = File(...), llm_mode: str = Form("full"),
                          report_options: str = Form(""), requirements: str = Form(""),
                          llm_preset: str = Form(""), llm_model: str = Form(""),
                          llm_base_url: str = Form(""), llm_api_key: str = Form(""),
                          allow_rule_only: str = Form(""),
                          async_job: str = Form("")):
        """网页分析默认走完整大模型语言分析（full），只影响本次请求，不改配置文件。

        full    事实抽取 + 数字归属 + 结论润色（产品默认，也是唯一正常路径）
        subject 仅论元归位（网页会升级为 full，除非内部测试旗标）
        off     纯规则（网页会升级为 full；仅当 allow_rule_only=1 时保留，供单测/内部排查）

        allow_rule_only  内部测试旗标，不在产品界面露出。为 1/true/yes/on 时才允许 off。
        """
        # 深拷贝一份配置，避免同一个进程里多个请求互相污染开关状态
        run_cfg = copy.deepcopy(cfg)
        preset_err = apply_llm_request(run_cfg, llm_preset, llm_model, llm_base_url, llm_api_key)
        if preset_err:
            return JSONResponse(status_code=400, content={"ok": False, "message": preset_err})
        mode, mode_err = resolve_web_llm_mode(llm_mode, allow_rule_only, run_cfg)
        if mode_err:
            return JSONResponse(status_code=400, content=mode_err)

        # 报告定制：只影响本请求的渲染，不改共享 cfg / 不改数值分析。
        try:
            ropts = parse_report_options(report_options or None, strict_empty=True)
        except ReportOptionsError as exc:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "message": str(exc),
                         "hint": "请至少选择一个内容模块，或省略 report_options 使用默认全量报告"},
            )

        from ..report.briefs import apply_brief
        try:
            ropts = apply_brief(ropts, requirements)
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"ok":False,"message":str(exc)})
        if not ropts["modules"]:
            return JSONResponse(status_code=400, content={"ok":False,"message":"生成要求与模块选项冲突，请至少保留一个模块"})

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
        launched_async = False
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
            if _truthy_flag(async_job):
                job_id = _register_job()
                thread = threading.Thread(
                    target=_run_analyze_job,
                    args=(job_id, tmp_path, tmp_dir, run_cfg, mode, ropts, llm_preset),
                    daemon=True,
                )
                thread.start()
                launched_async = True
                return {
                    "ok": True,
                    "async": True,
                    "job_id": job_id,
                    "status": "queued",
                    "stage": "queued",
                    "label": "已受理，等待解析",
                    "percent": 2,
                }
            payload = _analyze_to_payload(tmp_path, run_cfg, mode, ropts)
            payload["llm_preset"] = (llm_preset or "").strip()
            return payload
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
            if not launched_async:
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
