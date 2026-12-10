"""
Party Print Booth — FastAPI Application & Operator HUD Server
"""

from __future__ import annotations

import ctypes
import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

PROJECT_DIR = Path(__file__).resolve().parent.parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from src import db  # noqa: E402
from src.compositor import get_overlay_status, process_keeper_bytes  # noqa: E402
from src.config import PROJECT_ROOT, config  # noqa: E402
from src.print_worker import print_worker  # noqa: E402
from src.qr_svg import render_qr_svg  # noqa: E402
from src.zenfolio_client import zenfolio_client  # noqa: E402
from src.zenfolio_worker import zenfolio_worker  # noqa: E402

logger = logging.getLogger("party_booth.app")

# Windows Power Management flags (ES_DISPLAY_REQUIRED keeps 15.6" HUD awake)
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


def get_system_power_status() -> Dict[str, Any]:
    """Query Windows AC / battery status so the HUD alerts if laptop is unplugged."""
    if sys.platform != "win32":
        return {"ac_online": True, "on_battery": False, "has_battery": False, "battery_percent": None}
    try:
        sps = _SYSTEM_POWER_STATUS()
        ok = ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps))
        if not ok:
            return {"ac_online": None, "on_battery": False, "has_battery": None, "battery_percent": None}
        no_battery = bool(sps.BatteryFlag & 128) or sps.BatteryFlag == 255
        ac_online: Optional[bool] = None
        if sps.ACLineStatus == 1:
            ac_online = True
        elif sps.ACLineStatus == 0:
            ac_online = False
        pct: Optional[int] = None if sps.BatteryLifePercent > 100 else int(sps.BatteryLifePercent)
        on_battery = bool((not no_battery) and (ac_online is False))
        return {
            "ac_online": ac_online,
            "on_battery": on_battery,
            "has_battery": not no_battery,
            "battery_percent": pct,
        }
    except Exception as exc:
        logger.debug("GetSystemPowerStatus failed: %s", exc)
        return {"ac_online": None, "on_battery": False, "has_battery": None, "battery_percent": None}


def set_windows_power_stay_awake(enable: bool = True) -> None:
    """Prevent Windows laptop display sleep and USB-C tether/printer suspension."""
    if sys.platform == "win32":
        try:
            if enable:
                ctypes.windll.kernel32.SetThreadExecutionState(
                    ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
                )
            else:
                ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
        except Exception as exc:
            logger.warning("Windows stay-awake call notice: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.ensure_directories()
    db.init_db()
    db.recover_orphaned_print_jobs()
    db.recover_orphaned_zenfolio_jobs()

    set_windows_power_stay_awake(True)
    print_worker.start()
    zenfolio_worker.start()
    logger.info("Party Print Booth workers and Windows display/USB stay-awake active.")

    try:
        yield
    finally:
        print_worker.stop(timeout=5.0)
        zenfolio_worker.stop(timeout=5.0)
        set_windows_power_stay_awake(False)
        try:
            with db.get_connection() as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                conn.commit()
        except Exception as exc:
            logger.warning("SQLite WAL checkpoint notice on shutdown: %s", exc)
        logger.info("Party Print Booth shutdown complete.")


app = FastAPI(title="Party Print Booth", version="2.0.0", lifespan=lifespan)

static_dir = PROJECT_ROOT / "static"
templates_dir = PROJECT_ROOT / "templates"
static_dir.mkdir(parents=True, exist_ok=True)
templates_dir.mkdir(parents=True, exist_ok=True)

app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
templates = Jinja2Templates(directory=str(templates_dir))


# --- Request Models ---

class ConfirmJobRequest(BaseModel):
    copies: int = Field(..., ge=0, le=6)
    label: Optional[str] = None


class ConfirmBatchRequest(BaseModel):
    primary_job_id: int
    copies: int = Field(..., ge=0, le=6)
    digital_only_job_ids: List[int] = Field(default_factory=list)
    label: Optional[str] = None


class ConfirmAllDigitalRequest(BaseModel):
    label: Optional[str] = None


class LabelUpdateRequest(BaseModel):
    label: str = ""


class ReprintRequest(BaseModel):
    copies: int = Field(1, ge=1, le=6)


class ConsumablesSetRequest(BaseModel):
    tray: Optional[int] = Field(None, ge=0, le=100)
    ribbon: Optional[int] = Field(None, ge=0, le=200)


class ZenfolioToggleRequest(BaseModel):
    enabled: Optional[bool] = None


# --- Helpers ---

def _resolve_project_file(path_str: str) -> Path:
    p = Path(path_str)
    return p if p.is_absolute() else (PROJECT_ROOT / p)


def _build_hud_state() -> Dict[str, Any]:
    booth_state = db.get_booth_state()
    pending_copies_jobs = db.get_pending_copies_jobs()
    jobs = db.list_jobs(limit=60, include_discarded=False)
    remaining_copies = db.get_remaining_print_copies()

    pw_status = print_worker.get_status()
    active_elapsed = float(pw_status.get("active_copy_elapsed", 0.0) or 0.0)
    sec_per_print = float(getattr(config, "seconds_per_print", 41.0))
    queue_eta_seconds = float(print_worker.compute_queue_eta_seconds(remaining_copies))

    printer_info = {
        **pw_status,
        "name": pw_status.get("printer_name", getattr(config, "printer_name", "Canon SELPHY CP1500")),
        "dry_run": bool(pw_status.get("dry_run", getattr(config, "dry_run", False))),
        "tray_capacity": int(getattr(config, "tray_capacity", 18)),
        "ribbon_capacity": int(getattr(config, "ribbon_capacity", 54)),
        "seconds_per_print": sec_per_print,
        "active_copy_elapsed": active_elapsed,
    }

    zf_summary = zenfolio_worker.get_status()
    overlays = get_overlay_status(config)
    power = get_system_power_status()

    return {
        "event_name": config.event_name,
        "booth_state": booth_state,
        "printer": printer_info,
        "power": power,
        "overlays": overlays,
        "remaining_copies": remaining_copies,
        "queue_eta_seconds": queue_eta_seconds,
        "pending_copies_jobs": pending_copies_jobs,
        "latest_keeper": pending_copies_jobs[0] if pending_copies_jobs else (jobs[0] if jobs else None),
        "jobs": jobs,
        "zenfolio_summary": zf_summary,
    }


# --- Web UI & Health Routes ---

@app.get("/", response_class=HTMLResponse)
async def hud_index(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="hud.html",
        context={"event_name": config.event_name},
    )


@app.get("/api/health")
async def api_health():
    return {
        "status": "ok",
        "event_name": config.event_name,
        "dry_run": bool(getattr(config, "dry_run", False)),
    }


@app.get("/api/state")
async def api_state():
    return await run_in_threadpool(_build_hud_state)


@app.get("/api/gallery-qr.svg")
async def api_gallery_qr_svg():
    zf_status = await run_in_threadpool(zenfolio_worker.get_status)
    public_url = zenfolio_client.derive_public_gallery_url(
        config.zenfolio_gallery_url,
        zf_status.get("gallery_url") or "",
        config.zenfolio_public_gallery_url,
    )
    if not public_url:
        public_url = "https://www.tannerscholten.com/p143105713"
    svg_text = render_qr_svg(public_url)
    return Response(
        content=svg_text,
        media_type="image/svg+xml",
        headers={"Cache-Control": "no-store"},
    )


# --- Lightroom Keeper Ingest & Preview ---

@app.post("/api/ingest-keeper")
async def api_ingest_keeper(
    file: UploadFile = File(...),
    label: Optional[str] = Form(""),
    export_mode: Optional[str] = Form("hud_review"),
    rating: Optional[int] = Form(0),
):
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded JPEG file is empty.")

    original_filename = file.filename or "keeper.jpg"
    mode = (export_mode or "hud_review").strip().lower()
    if mode not in ("hud_review", "digital_only", "roaming_clean"):
        mode = "hud_review"
    is_roaming = mode == "roaming_clean"
    auto_digital = mode in ("digital_only", "roaming_clean")
    try:
        clean_rating = max(0, min(5, int(rating if rating is not None else 0)))
    except (TypeError, ValueError):
        clean_rating = 0

    def _process_and_insert() -> Dict[str, Any]:
        job_number = db.allocate_next_job_number()
        result = process_keeper_bytes(
            raw_bytes=raw_bytes,
            original_filename=original_filename,
            job_number=job_number,
            cfg=config,
            skip_framing=is_roaming,
        )
        return db.create_print_job(
            job_number=result.job_number,
            filename=result.filename,
            original_path=result.original_path,
            framed_path=result.framed_path,
            orientation=result.orientation,
            label=(label or "").strip(),
            auto_confirm_digital=auto_digital,
            job_mode="roaming" if is_roaming else "booth",
            upload_variant_override="original" if is_roaming else None,
            rating=clean_rating,
        )

    try:
        job = await run_in_threadpool(_process_and_insert)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if auto_digital:
        zenfolio_worker.wake()

    return {
        "success": True,
        "job_id": job["id"],
        "job_number": job["job_number"],
        "filename": job["filename"],
        "orientation": job["orientation"],
        "export_mode": mode,
        "job": job,
    }


@app.get("/api/jobs/{job_id}/preview")
async def api_job_preview(job_id: int, type: str = "framed"):
    job = await run_in_threadpool(db.get_job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    raw_path = job["original_path"] if type == "original" else job["framed_path"]
    file_path = _resolve_project_file(raw_path)
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Preview file not found on disk")

    return FileResponse(
        path=str(file_path),
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


# --- Operator Job Actions ---

@app.post("/api/jobs/confirm-batch")
async def api_confirm_batch(payload: ConfirmBatchRequest):
    try:
        res = await run_in_threadpool(
            db.confirm_group_burst,
            payload.primary_job_id,
            payload.copies,
            payload.digital_only_job_ids,
            payload.label,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not res.get("primary_job"):
        raise HTTPException(status_code=404, detail="Primary job not found")

    zenfolio_worker.wake()
    if payload.copies > 0:
        print_worker.wake()

    return {
        "status": "success",
        "primary_job": res["primary_job"],
        "digital_jobs": res["digital_jobs"],
    }


@app.post("/api/jobs/confirm-all-digital")
async def api_confirm_all_digital(payload: Optional[ConfirmAllDigitalRequest] = Body(default=None)):
    label = payload.label if payload else None
    jobs = await run_in_threadpool(db.confirm_all_pending_digital, label)
    if jobs:
        zenfolio_worker.wake()
    return {"status": "success", "jobs": jobs, "count": len(jobs)}


@app.post("/api/jobs/{job_id}/confirm")
async def api_confirm_job(job_id: int, payload: ConfirmJobRequest):
    try:
        job = await run_in_threadpool(db.confirm_job, job_id, payload.copies, payload.label)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    zenfolio_worker.wake()
    if payload.copies > 0:
        print_worker.wake()

    return {"status": "success", "job": job}


@app.post("/api/jobs/{job_id}/discard")
async def api_discard_job(job_id: int):
    job = await run_in_threadpool(db.discard_job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"status": "success", "job": job}


@app.patch("/api/jobs/{job_id}/label")
async def api_update_job_label(job_id: int, payload: LabelUpdateRequest):
    job = await run_in_threadpool(db.update_job_label, job_id, payload.label.strip())
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"status": "success", "job": job}


@app.post("/api/jobs/{job_id}/reprint")
async def api_reprint_job(job_id: int, payload: Optional[ReprintRequest] = None):
    copies = payload.copies if payload else 1
    try:
        job = await run_in_threadpool(db.reprint_job, job_id, copies)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    print_worker.wake()
    return {"status": "success", "job": job}


@app.post("/api/jobs/{job_id}/cancel")
async def api_cancel_job(job_id: int):
    existing = await run_in_threadpool(db.get_job, job_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Job not found")

    if existing.get("print_status") == "printing":
        job = await run_in_threadpool(db.cancel_job, job_id)
        cancel_fn = getattr(print_worker, "cancel_job", None)
        if callable(cancel_fn):
            cancel_fn(job_id)
        return {"status": "success", "cancelling": True, "job": job}

    job = await run_in_threadpool(db.cancel_job, job_id)
    print_worker.wake()
    return {"status": "success", "job": job}


# --- Printer & Consumables Controls ---

@app.post("/api/printer/pause")
async def api_printer_pause():
    state = await run_in_threadpool(db.set_queue_paused, True, "manual")
    print_worker.wake()
    return {"status": "success", "booth_state": state}


@app.post("/api/printer/resume")
async def api_printer_resume():
    try:
        state = await run_in_threadpool(db.set_queue_paused, False, "")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    print_worker.wake()
    return {"status": "success", "booth_state": state}


@app.post("/api/consumables/reload-tray")
async def api_reload_tray():
    state = await run_in_threadpool(db.reload_tray)
    print_worker.wake()
    return {"status": "success", "booth_state": state}


@app.post("/api/consumables/swap-ribbon")
async def api_swap_ribbon():
    state = await run_in_threadpool(db.swap_ribbon)
    print_worker.wake()
    return {"status": "success", "booth_state": state}


@app.post("/api/consumables/set")
async def api_set_consumables(payload: ConsumablesSetRequest):
    state = await run_in_threadpool(db.set_consumables, payload.tray, payload.ribbon)
    print_worker.wake()
    return {"status": "success", "booth_state": state}


@app.post("/api/session/reset")
async def api_reset_session():
    state = await run_in_threadpool(db.reset_event_session)
    return {"status": "success", "booth_state": state}


# --- Zenfolio Controls ---

@app.post("/api/zenfolio/toggle")
async def api_zenfolio_toggle(payload: Optional[ZenfolioToggleRequest] = None):
    if payload is not None and payload.enabled is not None:
        new_enabled = bool(payload.enabled)
    else:
        current = await run_in_threadpool(db.get_booth_state)
        new_enabled = not bool(current.get("zenfolio_enabled", 1))

    summary = await run_in_threadpool(zenfolio_worker.set_enabled, new_enabled)
    return {"status": "success", "zenfolio_summary": summary}


@app.post("/api/zenfolio/retry-failed")
async def api_zenfolio_retry_failed():
    requeued = await run_in_threadpool(zenfolio_worker.retry_failed)
    return {"status": "success", "requeued": requeued}
