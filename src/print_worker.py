"""Silent Win32 GDI print worker for Canon SELPHY CP1500 (Party Print Booth).

Implements:
- Single-copy-at-a-time pacing on a dedicated daemon thread so Win32 Print Spooler's
  asynchronous <0.5s EndDoc() handoff and ~3-6s usbprint RAM-buffer flush never break
  HUD progress ("Printing 2 of 4"), Pause/Resume, Cancel, or pre-sheet consumables
  auto-pause (Tray 18 / Ribbon 54, including Print #54 dual depletion).
- Non-admin per-user DEVMODE cloning (GetPrinter levels 9 -> 8 -> 2 + optional
  DocumentProperties merge) preserving private borderless/postcard driver bytes, paired
  with post-DC GetDeviceCaps(HORZRES/VERTRES) lossless 90-degree rotation so portrait and
  landscape photos never print sideways or shrunk.
- Single-pass subpixel LANCZOS 'Cover' rasterization to exact (HORZRES, VERTRES) RGB
  drawn at non-negative (0, 0, HORZRES, VERTRES) via PIL.ImageWin.Dib, avoiding both
  white edge slivers (1.500:1 vs RP-108 1.480:1) and XPS/IPP negative-coordinate bugs.
- Full cross-platform / headless dry_run mode sleeping in responsive 0.2s ticks.
"""

from __future__ import annotations

import logging
from pathlib import Path
import sys
import threading
import time
from typing import Any, Dict, Optional, Set, Tuple
import uuid

from PIL import Image, ImageOps

from src import db
from src.config import config as default_config

logger = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"

try:
    if IS_WINDOWS:
        import pywintypes
        import win32con
        import win32gui
        import win32print
        import win32ui
        from PIL import ImageWin

        HAS_WIN32 = True
        _WIN32_ERRORS: Tuple[type[BaseException], ...] = (
            ValueError,
            NotImplementedError,
            OSError,
            pywintypes.error,
        )
    else:
        HAS_WIN32 = False
        _WIN32_ERRORS = (ValueError, NotImplementedError, OSError)
except ImportError:
    HAS_WIN32 = False
    _WIN32_ERRORS = (ValueError, NotImplementedError, OSError)

# Win32 spooler bitmask constants (defined explicitly for cross-platform unit testing)
JOB_STATUS_PAUSED = 0x00000001
JOB_STATUS_ERROR = 0x00000002
JOB_STATUS_DELETING = 0x00000004
JOB_STATUS_SPOOLING = 0x00000008
JOB_STATUS_PRINTING = 0x00000010
JOB_STATUS_OFFLINE = 0x00000020
JOB_STATUS_PAPEROUT = 0x00000040
JOB_STATUS_PRINTED = 0x00000080
JOB_STATUS_DELETED = 0x00000100
JOB_STATUS_BLOCKED_DEVQ = 0x00000200
JOB_STATUS_USER_INTERVENTION = 0x00000400

PRINTER_STATUS_PAUSED = 0x00000001
PRINTER_STATUS_ERROR = 0x00000002
PRINTER_STATUS_PAPER_JAM = 0x00000008
PRINTER_STATUS_PAPER_OUT = 0x00000010
PRINTER_STATUS_MANUAL_FEED = 0x00000020
PRINTER_STATUS_PAPER_PROBLEM = 0x00000040
PRINTER_STATUS_OFFLINE = 0x00000080
PRINTER_STATUS_OUTPUT_BIN_FULL = 0x00000800
PRINTER_STATUS_NOT_AVAILABLE = 0x00001000
PRINTER_STATUS_NO_TONER = 0x00040000
PRINTER_STATUS_USER_INTERVENTION = 0x00100000
PRINTER_STATUS_OUT_OF_MEMORY = 0x00200000
PRINTER_STATUS_DOOR_OPEN = 0x00400000

PRINTER_ATTRIBUTE_WORK_OFFLINE = 0x00000400


def align_image_to_dc_orientation(img: Image.Image, dc_width: int, dc_height: int) -> Image.Image:
    """Losslessly transpose image 90 deg if image aspect orientation differs from DC."""
    if dc_width <= 0 or dc_height <= 0:
        raise ValueError(f"Invalid Printer DC dimensions: {dc_width}x{dc_height}")
    img_is_landscape = img.width >= img.height
    dc_is_landscape = dc_width >= dc_height
    if img_is_landscape != dc_is_landscape:
        return img.transpose(Image.Transpose.ROTATE_90)
    return img


def render_cover_raster(img: Image.Image, dc_width: int, dc_height: int) -> Image.Image:
    """Orient and single-pass LANCZOS 'Cover'-scale image to exact (dc_width, dc_height) RGB.

    Using max(scale_x, scale_y) ('Cover') ensures 1.500:1 framed masters fill ~1.480:1 to
    ~1.513:1 SELPHY borderless canvases edge-to-edge with zero white slivers, while 1:1
    target sizing avoids Win32 StretchDIBits negative-offset and COLORONCOLOR artifacts.
    """
    oriented = align_image_to_dc_orientation(img, dc_width, dc_height).convert("RGB")
    src_w, src_h = oriented.size
    src_aspect = src_w / src_h
    dst_aspect = dc_width / dc_height

    if abs(src_aspect - dst_aspect) < 1e-6:
        box = (0.0, 0.0, float(src_w), float(src_h))
    elif src_aspect > dst_aspect:
        crop_w = src_h * dst_aspect
        x0 = (src_w - crop_w) / 2.0
        box = (x0, 0.0, x0 + crop_w, float(src_h))
    else:
        crop_h = src_w / dst_aspect
        y0 = (src_h - crop_h) / 2.0
        box = (0.0, y0, float(src_w), y0 + crop_h)

    return oriented.resize((dc_width, dc_height), Image.Resampling.LANCZOS, box=box)


def check_borderless_dc_metrics(
    horz_res: int,
    vert_res: int,
    phys_width: int,
    phys_height: int,
    offset_x: int,
    offset_y: int,
    dpi_x: int,
    dpi_y: int,
) -> Optional[str]:
    """Return an actionable warning string if the Printer DC is in Bordered margin mode."""
    safe_dpi_x = max(1, int(dpi_x or 300))
    safe_dpi_y = max(1, int(dpi_y or 300))
    offset_x_mm = max(0, int(offset_x)) * 25.4 / safe_dpi_x
    offset_y_mm = max(0, int(offset_y)) * 25.4 / safe_dpi_y
    unprinted_w_mm = max(0, int(phys_width) - int(horz_res)) * 25.4 / safe_dpi_x
    unprinted_h_mm = max(0, int(phys_height) - int(vert_res)) * 25.4 / safe_dpi_y

    if offset_x_mm > 1.7 or offset_y_mm > 1.7 or unprinted_w_mm > 3.4 or unprinted_h_mm > 3.4:
        return (
            f"Bordered margins detected on printer DC "
            f"(offset={offset_x_mm:.1f}x{offset_y_mm:.1f} mm, printable={horz_res}x{vert_res} "
            f"of {phys_width}x{phys_height} px). Open Windows Settings -> Printers & scanners "
            f"-> Canon SELPHY CP1500 -> Printing preferences and enable Postcard Borderless."
        )
    return None


def decode_spooler_fault(
    job_status: int = 0,
    printer_status: int = 0,
    printer_attributes: int = 0,
) -> Optional[str]:
    """Decode Win32 job/printer status flags into an actionable fault message, or None."""
    reasons = []
    if printer_attributes & PRINTER_ATTRIBUTE_WORK_OFFLINE:
        reasons.append("Printer is set to Work Offline / USB-C disconnected")
    if (job_status & JOB_STATUS_OFFLINE) or (printer_status & PRINTER_STATUS_OFFLINE):
        reasons.append("Printer offline (check CP1500 power & USB-C cable)")
    if (job_status & JOB_STATUS_PAPEROUT) or (printer_status & PRINTER_STATUS_PAPER_OUT):
        reasons.append("Printer reports out of paper (check RP-108 cassette)")
    if printer_status & PRINTER_STATUS_PAPER_JAM:
        reasons.append("Paper jam detected on printer")
    if printer_status & PRINTER_STATUS_NO_TONER:
        reasons.append("Ink cassette depleted on printer")
    if printer_status & PRINTER_STATUS_DOOR_OPEN:
        reasons.append("Printer cassette cover/door open")
    if (job_status & JOB_STATUS_USER_INTERVENTION) or (printer_status & PRINTER_STATUS_USER_INTERVENTION):
        reasons.append("Printer requires operator attention on LCD screen")
    if job_status & JOB_STATUS_BLOCKED_DEVQ:
        reasons.append("Printer queue blocked by device fault")
    if (job_status & JOB_STATUS_ERROR) or (printer_status & PRINTER_STATUS_ERROR):
        reasons.append("Printer hardware/spooler error")

    if not reasons:
        return None
    # Deduplicate while preserving order
    unique = list(dict.fromkeys(reasons))
    return "; ".join(unique)


def get_cloned_session_devmode(hprinter: Any, printer_name: str, is_landscape: bool) -> Any:
    """Clone user/default DEVMODE preserving private dmDriverExtra bytes (Borderless/Postcard)."""
    if not HAS_WIN32:
        return None

    devmode = None
    for level in (9, 8, 2):
        try:
            info = win32print.GetPrinter(hprinter, level)
            if isinstance(info, dict):
                candidate = info.get("pDevMode")
                if candidate is not None:
                    devmode = candidate
                    break
        except _WIN32_ERRORS:
            continue

    if devmode is None:
        return None

    try:
        devmode.Orientation = (
            win32con.DMORIENT_LANDSCAPE if is_landscape else win32con.DMORIENT_PORTRAIT
        )
        devmode.Fields |= win32con.DM_ORIENTATION
        # Force 1 copy per GDI job so PrintWorker paces every single physical sheet.
        devmode.Copies = 1
        devmode.Fields |= win32con.DM_COPIES

        if hasattr(win32print, "DocumentProperties"):
            mode_flags = win32con.DM_IN_BUFFER | win32con.DM_OUT_BUFFER
            win32print.DocumentProperties(0, hprinter, printer_name, devmode, devmode, mode_flags)
    except _WIN32_ERRORS as exc:
        logger.debug("DEVMODE customization warning on '%s': %s", printer_name, exc)

    return devmode


class PrintWorker:
    """Single-writer background daemon worker pacing 1 physical print sheet at a time."""

    SPOOLER_TIMEOUT_SECONDS = 120.0
    FAULT_SUSTAIN_SECONDS = 2.0

    def __init__(self, cfg: Optional[Any] = None) -> None:
        self._explicit_cfg = cfg
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._cancel_job_ids: Set[int] = set()
        self._current_job_id: Optional[int] = None
        self._current_job_number: Optional[int] = None
        self._current_copy: int = 0
        self._total_copies: int = 0
        self._copy_started_mono: Optional[float] = None
        self._active_doc_name: Optional[str] = None
        self._active_spooler_job_id: Optional[int] = None

        self._borderless_warning: Optional[str] = None
        self._last_error: Optional[str] = None
        self._printer_online_cache: bool = True
        self._last_probe_mono: float = 0.0

    @property
    def _cfg(self) -> Any:
        return self._explicit_cfg if self._explicit_cfg is not None else default_config

    @property
    def printer_name(self) -> str:
        return str(getattr(self._cfg, "printer_name", "Canon SELPHY CP1500"))

    @property
    def dry_run(self) -> bool:
        return bool(getattr(self._cfg, "dry_run", False))

    @property
    def seconds_per_print(self) -> float:
        return max(0.05, float(getattr(self._cfg, "seconds_per_print", 41.0)))

    def start(self) -> None:
        """Recover orphaned printing rows and start the background print worker thread."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._wake_event.clear()

        try:
            recovered = db.recover_orphaned_print_jobs()
            if recovered:
                logger.info("Recovered %d orphaned in-flight print job(s) on startup.", recovered)
        except Exception as exc:
            logger.warning("Could not run recover_orphaned_print_jobs on start: %s", exc)

        with self._lock:
            self._thread = threading.Thread(
                target=self._run_loop,
                name="selphy-print-worker",
                daemon=True,
            )
            self._thread.start()
        logger.info(
            "PrintWorker started (printer='%s', dry_run=%s, cycle=%.1fs).",
            self.printer_name,
            self.dry_run,
            self.seconds_per_print,
        )

    def stop(self, timeout: float = 5.0) -> None:
        """Signal worker shutdown and join thread cleanly before SQLite WAL checkpoint."""
        self._stop_event.set()
        self._wake_event.set()
        with self._lock:
            thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        with self._lock:
            if self._thread is not None and not self._thread.is_alive():
                self._thread = None
        logger.info("PrintWorker stopped.")

    def wake(self) -> None:
        """Wake the worker immediately when jobs are confirmed, resumed, or reprinted."""
        self._wake_event.set()

    notify = wake

    def cancel_job(self, job_id: int) -> bool:
        """Signal immediate cancellation of job_id (race-free across gate/decode/print phases)."""
        jid = int(job_id)
        active_spooler_id = None
        active_doc = None
        is_current = False

        with self._lock:
            self._cancel_job_ids.add(jid)
            if self._current_job_id == jid:
                active_spooler_id = self._active_spooler_job_id
                active_doc = self._active_doc_name
                is_current = True

        if not is_current:
            try:
                row = db.get_job(jid)
                if row is None or row.get("print_status") != "printing":
                    with self._lock:
                        if self._current_job_id != jid:
                            self._cancel_job_ids.discard(jid)
                else:
                    is_current = True
            except Exception:
                pass

        self._wake_event.set()

        # Best-effort immediate WinSpool deletion using a separate printer handle
        if is_current and not self.dry_run and HAS_WIN32:
            self._try_delete_spooler_job(self.printer_name, active_spooler_id, active_doc)

        return is_current

    request_cancel = cancel_job

    def get_active_copy_elapsed(self) -> float:
        """Seconds elapsed on the currently printing sheet (0.0 if idle)."""
        with self._lock:
            if self._current_job_id is None or self._copy_started_mono is None:
                return 0.0
            return max(0.0, time.monotonic() - self._copy_started_mono)

    def compute_queue_eta_seconds(self, remaining_copies: Optional[int] = None) -> int:
        """Compute smooth second-by-second Queue ETA across all queued/printing/paused copies."""
        if remaining_copies is None:
            try:
                remaining_copies = int(db.get_remaining_print_copies())
            except Exception:
                remaining_copies = 0

        rem = max(0, int(remaining_copies))
        if rem == 0:
            return 0

        cycle = self.seconds_per_print
        elapsed = min(cycle, self.get_active_copy_elapsed())
        return max(0, round(rem * cycle - elapsed))

    def _probe_printer_online(self) -> bool:
        if self.dry_run:
            return True
        if not HAS_WIN32:
            return False
        now = time.monotonic()
        if (now - self._last_probe_mono) < 3.0:
            return self._printer_online_cache
        self._last_probe_mono = now

        hprinter = None
        try:
            hprinter = win32print.OpenPrinter(self.printer_name)
            info2 = win32print.GetPrinter(hprinter, 2)
            p_status = int(info2.get("Status", 0))
            p_attrs = int(info2.get("Attributes", 0))
            fault = decode_spooler_fault(0, p_status, p_attrs)
            self._printer_online_cache = fault is None
        except _WIN32_ERRORS:
            self._printer_online_cache = False
        finally:
            if hprinter is not None:
                try:
                    win32print.ClosePrinter(hprinter)
                except _WIN32_ERRORS:
                    pass
        return self._printer_online_cache

    def get_status(self) -> Dict[str, Any]:
        """Return thread-safe live printer telemetry for GET /api/state."""
        try:
            booth = db.get_booth_state()
        except Exception:
            booth = {"queue_paused": 0, "pause_reason": ""}

        queue_paused = bool(booth.get("queue_paused", 0))
        pause_reason = str(booth.get("pause_reason", "") or "")
        dry_run = self.dry_run
        cycle = self.seconds_per_print

        with self._lock:
            running = bool(self._thread is not None and self._thread.is_alive())
            cur_job_id = self._current_job_id
            cur_job_num = self._current_job_number
            cur_copy = self._current_copy
            tot_copies = self._total_copies
            started = self._copy_started_mono
            borderless_warn = self._borderless_warning
            last_err = self._last_error

        elapsed = max(0.0, time.monotonic() - started) if (cur_job_id is not None and started is not None) else 0.0
        online = self._probe_printer_online() if cur_job_id is None else True

        if queue_paused and pause_reason == "printer_error":
            status_label = "Error"
            state_code = "error"
        elif queue_paused:
            status_label = "Paused"
            state_code = "paused"
        elif cur_job_id is not None:
            status_label = "Dry Run (Printing)" if dry_run else "Printing"
            state_code = "printing"
        elif dry_run:
            status_label = "Dry Run"
            state_code = "dry_run"
        elif not online:
            status_label = "Offline"
            state_code = "offline"
        else:
            status_label = "Online"
            state_code = "idle"

        return {
            "name": self.printer_name,
            "printer_name": self.printer_name,
            "dry_run": dry_run,
            "running": running,
            "online": online,
            "status": status_label,
            "state": state_code,
            "pause_reason": pause_reason,
            "current_job_id": cur_job_id,
            "current_job_number": cur_job_num,
            "current_copy": cur_copy,
            "total_copies": tot_copies,
            "active_copy_elapsed": round(elapsed, 2),
            "active_copy_remaining": round(max(0.0, cycle - elapsed), 2) if cur_job_id is not None else 0.0,
            "seconds_per_print": cycle,
            "borderless_warning": borderless_warn,
            "last_error": last_err,
        }

    # --- Internal Worker Loop ---

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                progressed = self._step_once()
                if not progressed and not self._stop_event.is_set():
                    self._wake_event.wait(timeout=0.35)
                    self._wake_event.clear()
            except Exception as exc:
                logger.exception("Unhandled error in PrintWorker loop: %s", exc)
                with self._lock:
                    self._last_error = str(exc)
                self._stop_event.wait(timeout=1.0)

    def _step_once(self) -> bool:
        """Process at most ONE physical/simulated copy. Return True if work ran."""
        booth = db.get_booth_state()
        if booth.get("queue_paused", 0):
            return False

        candidate = db.peek_next_printable_job()
        if candidate is None:
            return False

        job_id = int(candidate["id"])

        # Phase 0: Atomic pre-copy consumables & pause gate BEFORE touching printer
        allowed, reason, state = db.check_and_gate_consumables(job_id)
        if not allowed:
            if reason in ("tray_empty", "ribbon_empty", "tray_and_ribbon_empty"):
                logger.warning(
                    "Consumables depleted before Job #%s copy (%s): tray=%s, ribbon=%s. Queue auto-paused.",
                    candidate.get("job_number"),
                    reason,
                    state.get("tray_remaining"),
                    state.get("ribbon_remaining"),
                )
            # If queue wasn't paused globally (e.g. only this job changed state), keep scanning immediately.
            return not bool(state.get("queue_paused", 0))

        with self._lock:
            self._current_job_id = job_id
            self._current_job_number = int(candidate.get("job_number") or 0)
            self._copy_started_mono = time.monotonic()

        try:
            job = db.get_job(job_id)
            if job is None:
                return True

            copies_before = int(job["copies_printed"])
            copies_req = int(job["copies_requested"])

            if self._consume_cancel_signal(job_id, copies_before):
                db.mark_job_print_cancelled_unprinted(job_id)
                return True

            if job["print_status"] in ("cancelled", "discarded") or copies_before >= copies_req:
                return True

            # Validate framed JPEG exists and decodes cleanly before GDI/dry-run submission
            framed_path = Path(job["framed_path"])
            try:
                with Image.open(framed_path) as src_img:
                    src_img.load()
                    img_rgb = ImageOps.exif_transpose(src_img).convert("RGB")
            except Exception as exc:
                err_msg = f"Cannot read framed JPEG '{framed_path}': {exc}"
                logger.error("Job #%s failed image load: %s", job.get("job_number"), err_msg)
                with self._lock:
                    self._last_error = err_msg
                db.pause_on_printer_error(job_id, err_msg, fatal=True)
                return True

            copy_index = copies_before + 1
            doc_name = f"PPB_J{int(job['job_number']):04d}_C{copy_index}_{uuid.uuid4().hex[:6]}"
            t_submit = time.monotonic()

            with self._lock:
                self._current_job_number = int(job["job_number"])
                self._current_copy = copy_index
                self._total_copies = copies_req
                self._copy_started_mono = t_submit
                self._active_doc_name = doc_name
                self._active_spooler_job_id = None

            if self.dry_run:
                self._execute_dry_run_copy(job_id, img_rgb, copies_before, t_submit)
            else:
                self._execute_win32_copy(job_id, img_rgb, doc_name, copies_before, t_submit)
        finally:
            with self._lock:
                self._cancel_job_ids.discard(job_id)
                self._current_job_id = None
                self._current_job_number = None
                self._current_copy = 0
                self._total_copies = 0
                self._copy_started_mono = None
                self._active_doc_name = None
                self._active_spooler_job_id = None

        return True

    def _is_job_cancelled(self, job_id: int, copies_before: int) -> bool:
        with self._lock:
            if job_id in self._cancel_job_ids:
                return True
        latest = db.get_job(job_id)
        if latest is None:
            return True
        if latest["print_status"] in ("cancelled", "discarded"):
            return True
        latest_req = int(latest["copies_requested"])
        if latest_req <= copies_before:
            return True
        # Live-refresh _total_copies so '+1 Copy' clicked mid-print updates HUD immediately
        with self._lock:
            if self._current_job_id == job_id:
                self._total_copies = latest_req
        return False

    def _consume_cancel_signal(self, job_id: int, copies_before: int) -> bool:
        cancelled = self._is_job_cancelled(job_id, copies_before)
        if cancelled:
            with self._lock:
                self._cancel_job_ids.discard(job_id)
        return cancelled

    def _execute_dry_run_copy(
        self,
        job_id: int,
        img_rgb: Image.Image,
        copies_before: int,
        t_submit: float,
    ) -> None:
        """Simulate 41s CP1500 physical print cycle in responsive 0.2s ticks."""
        # Verify orientation & cover geometry deterministically without Win32 GDI
        sim_dc_w, sim_dc_h = (1232, 1844)  # Native Portrait SELPHY DC default test
        _ = align_image_to_dc_orientation(img_rgb, sim_dc_w, sim_dc_h)

        with self._lock:
            self._last_error = None

        cycle = self.seconds_per_print
        intake_grace = min(2.5, cycle * 0.4)

        while not self._stop_event.is_set():
            elapsed = time.monotonic() - t_submit
            if self._consume_cancel_signal(job_id, copies_before):
                if elapsed < intake_grace:
                    logger.info("Dry-run Job id=%d cancelled pre-intake (%.2fs); 0 sheets charged.", job_id, elapsed)
                    db.mark_job_print_cancelled_unprinted(job_id)
                else:
                    remaining_eject = max(0.0, cycle - elapsed)
                    logger.info(
                        "Dry-run Job id=%d cancelled mid-pass (%.2fs); waiting %.2fs simulated ejection (1 sheet charged).",
                        job_id,
                        elapsed,
                        remaining_eject,
                    )
                    eject_deadline = time.monotonic() + remaining_eject
                    while not self._stop_event.is_set():
                        rem = eject_deadline - time.monotonic()
                        if rem <= 0:
                            break
                        self._stop_event.wait(timeout=min(0.2, rem))
                    if not self._stop_event.is_set():
                        db.record_copy_printed(job_id, cancelled=True)
                return

            if elapsed >= cycle:
                db.record_copy_printed(job_id, cancelled=False)
                return

            sleep_chunk = min(0.2, max(0.01, cycle - elapsed))
            self._stop_event.wait(timeout=sleep_chunk)

    def _execute_win32_copy(
        self,
        job_id: int,
        img_rgb: Image.Image,
        doc_name: str,
        copies_before: int,
        t_submit: float,
    ) -> None:
        """Submit 1 copy via Win32 GDI and pace across spooler + 41s physical ejection."""
        if not HAS_WIN32:
            err = "pywin32 / Windows GDI is unavailable; enable printer.dry_run or run on Windows."
            with self._lock:
                self._last_error = err
            db.pause_on_printer_error(job_id, err, fatal=False)
            return

        printer_name = self.printer_name
        try:
            spooler_job_id = self._submit_single_copy_gdi(printer_name, img_rgb, doc_name)
        except Exception as exc:
            err = f"Failed to submit print job to '{printer_name}': {exc}"
            logger.error(err)
            with self._lock:
                self._last_error = err
            db.pause_on_printer_error(job_id, err, fatal=False)
            return

        with self._lock:
            self._active_spooler_job_id = spooler_job_id
            self._last_error = None

        cycle = self.seconds_per_print
        intake_grace = min(2.5, cycle * 0.4)
        fault_started_at: Optional[float] = None
        seen_in_spooler = spooler_job_id is not None

        hprinter = None
        try:
            while not self._stop_event.is_set():
                elapsed = time.monotonic() - t_submit

                # Inspect Windows Print Spooler queue & printer status with transient USB/RPC resilience
                matching_job = None
                p_status = 0
                p_attrs = 0
                spool_query_error: Optional[str] = None

                try:
                    if hprinter is None:
                        hprinter = win32print.OpenPrinter(printer_name)
                    matching_job, p_status, p_attrs = self._query_spooler_state(
                        hprinter, doc_name, spooler_job_id
                    )
                except _WIN32_ERRORS as exc:
                    spool_query_error = f"WinSpool communication error on '{printer_name}': {exc}"
                    logger.warning(spool_query_error)
                    if hprinter is not None:
                        try:
                            win32print.ClosePrinter(hprinter)
                        except _WIN32_ERRORS:
                            pass
                        hprinter = None

                if matching_job is not None:
                    seen_in_spooler = True
                    jid_found = matching_job.get("JobId")
                    if jid_found and spooler_job_id is None:
                        spooler_job_id = int(jid_found)
                        with self._lock:
                            self._active_spooler_job_id = spooler_job_id

                j_status = int(matching_job.get("Status", 0)) if matching_job else 0

                # 1. Check operator cancellation
                if self._consume_cancel_signal(job_id, copies_before):
                    deleted_ok = False
                    if matching_job is not None or spooler_job_id is not None:
                        deleted_ok = self._try_delete_spooler_job(printer_name, spooler_job_id, doc_name)

                    already_printing_hw = bool(j_status & JOB_STATUS_PRINTING) or (
                        seen_in_spooler and matching_job is None and spool_query_error is None
                    )
                    if deleted_ok and elapsed < intake_grace and not already_printing_hw:
                        logger.info("Job id=%d aborted in spooler before hardware intake; 0 sheets charged.", job_id)
                        db.mark_job_print_cancelled_unprinted(job_id)
                        return

                    # Sheet already pulled into CP1500: wait out ejection cooldown so next guest doesn't collide
                    remaining_eject = max(0.0, cycle - elapsed)
                    logger.info(
                        "Job id=%d cancelled mid-pass; waiting %.1fs for current sheet ejection (1 sheet charged).",
                        job_id,
                        remaining_eject,
                    )
                    eject_deadline = time.monotonic() + remaining_eject
                    while not self._stop_event.is_set():
                        rem = eject_deadline - time.monotonic()
                        if rem <= 0:
                            break
                        self._stop_event.wait(timeout=min(0.25, rem))
                    if not self._stop_event.is_set():
                        db.record_copy_printed(job_id, cancelled=True)
                    return

                # 2. Check hardware / spooler fault flags or transient WinSpool error (debounced 2.0s)
                fault_msg = spool_query_error or decode_spooler_fault(j_status, p_status, p_attrs)
                if fault_msg:
                    if fault_started_at is None:
                        fault_started_at = time.monotonic()
                    elif (time.monotonic() - fault_started_at) >= self.FAULT_SUSTAIN_SECONDS:
                        logger.error("Printer fault during Job id=%d: %s", job_id, fault_msg)
                        with self._lock:
                            self._last_error = fault_msg
                        db.pause_on_printer_error(job_id, fault_msg, fatal=False)
                        return
                else:
                    fault_started_at = None

                # 3. Guard against permanently hung spooler queue
                if elapsed >= self.SPOOLER_TIMEOUT_SECONDS and matching_job is not None:
                    self._try_delete_spooler_job(printer_name, spooler_job_id, doc_name)
                    err = f"Spooler timed out after {self.SPOOLER_TIMEOUT_SECONDS:.0f}s on '{printer_name}'."
                    logger.error(err)
                    with self._lock:
                        self._last_error = err
                    db.pause_on_printer_error(job_id, err, fatal=True)
                    return

                # 4. Hybrid completion: spooler empty (without query error) AND 41s physical cycle elapsed
                spooler_done = spool_query_error is None and (
                    (matching_job is None and elapsed >= 0.6)
                    or bool(
                        matching_job is not None
                        and (j_status & JOB_STATUS_PRINTED)
                        and (j_status & JOB_STATUS_DELETED)
                    )
                )
                if spooler_done and fault_msg is None and elapsed >= cycle:
                    db.record_copy_printed(job_id, cancelled=False)
                    return

                self._stop_event.wait(timeout=0.35)
        finally:
            if hprinter is not None:
                try:
                    win32print.ClosePrinter(hprinter)
                except _WIN32_ERRORS:
                    pass

    def _submit_single_copy_gdi(
        self,
        printer_name: str,
        img_rgb: Image.Image,
        doc_name: str,
    ) -> Optional[int]:
        """Open printer, validate status, render LANCZOS Cover DIB, and submit 1-page GDI doc."""
        hprinter = win32print.OpenPrinter(printer_name)
        dc = None
        doc_started = False
        spooler_job_id: Optional[int] = None

        try:
            # Pre-check offline/hardware fault BEFORE queueing a job into spoolsv.exe
            info2 = win32print.GetPrinter(hprinter, 2)
            pre_fault = decode_spooler_fault(
                0,
                int(info2.get("Status", 0)),
                int(info2.get("Attributes", 0)),
            )
            if pre_fault:
                raise RuntimeError(pre_fault)

            is_landscape = img_rgb.width >= img_rgb.height
            devmode = get_cloned_session_devmode(hprinter, printer_name, is_landscape=is_landscape)

            if devmode is not None:
                hdc_handle = win32gui.CreateDC("WINSPOOL", printer_name, devmode)
                try:
                    dc = win32ui.CreateDCFromHandle(hdc_handle)
                except Exception:
                    win32gui.DeleteDC(hdc_handle)
                    raise
            else:
                dc = win32ui.CreateDC()
                dc.CreatePrinterDC(printer_name)

            dc_w = int(dc.GetDeviceCaps(win32con.HORZRES))
            dc_h = int(dc.GetDeviceCaps(win32con.VERTRES))
            phys_w = int(dc.GetDeviceCaps(win32con.PHYSICALWIDTH))
            phys_h = int(dc.GetDeviceCaps(win32con.PHYSICALHEIGHT))
            off_x = int(dc.GetDeviceCaps(win32con.PHYSICALOFFSETX))
            off_y = int(dc.GetDeviceCaps(win32con.PHYSICALOFFSETY))
            dpi_x = int(dc.GetDeviceCaps(win32con.LOGPIXELSX))
            dpi_y = int(dc.GetDeviceCaps(win32con.LOGPIXELSY))

            border_warn = check_borderless_dc_metrics(
                dc_w, dc_h, phys_w, phys_h, off_x, off_y, dpi_x, dpi_y
            )
            with self._lock:
                prev_warn = self._borderless_warning
                self._borderless_warning = border_warn
            if border_warn and border_warn != prev_warn:
                logger.warning(border_warn)

            raster_rgb = render_cover_raster(img_rgb, dc_w, dc_h)
            dib = ImageWin.Dib(raster_rgb)

            ret = dc.StartDoc(doc_name)
            doc_started = True
            if isinstance(ret, int) and ret > 0:
                spooler_job_id = ret

            dc.StartPage()
            dib.draw(dc.GetHandleOutput(), (0, 0, dc_w, dc_h))
            dc.EndPage()
            dc.EndDoc()
            doc_started = False

            # Capture exact JobId immediately from EnumJobs by unique pDocument string
            if spooler_job_id is None:
                matched, _, _ = self._query_spooler_state(hprinter, doc_name, None)
                if matched and matched.get("JobId"):
                    spooler_job_id = int(matched["JobId"])

            return spooler_job_id
        except Exception:
            if doc_started and dc is not None:
                try:
                    dc.AbortDoc()
                except Exception:
                    pass
            raise
        finally:
            if dc is not None:
                try:
                    dc.DeleteDC()
                except Exception:
                    pass
            try:
                win32print.ClosePrinter(hprinter)
            except _WIN32_ERRORS:
                pass

    @staticmethod
    def _query_spooler_state(
        hprinter: Any,
        doc_name: Optional[str],
        spooler_job_id: Optional[int],
    ) -> Tuple[Optional[Dict[str, Any]], int, int]:
        """Return (matching_job_dict_or_None, printer_status, printer_attributes)."""
        info2 = win32print.GetPrinter(hprinter, 2)
        p_status = int(info2.get("Status", 0))
        p_attrs = int(info2.get("Attributes", 0))

        jobs = win32print.EnumJobs(hprinter, 0, 127, 2)
        matched = None
        for job in jobs:
            if doc_name and job.get("pDocument") == doc_name:
                matched = job
                break
            if spooler_job_id is not None and int(job.get("JobId", -1)) == int(spooler_job_id):
                matched = job
                break

        return matched, p_status, p_attrs

    @staticmethod
    def _try_delete_spooler_job(
        printer_name: str,
        spooler_job_id: Optional[int],
        doc_name: Optional[str],
    ) -> bool:
        """Attempt Win32 SetJob(..., JOB_CONTROL_DELETE) using admin or job-owner access."""
        if not HAS_WIN32:
            return False

        for defaults in (
            {"DesiredAccess": win32print.PRINTER_ACCESS_ADMINISTER},
            None,  # Job owner has JOB_ACCESS_ADMINISTER via standard PRINTER_ACCESS_USE
        ):
            hprinter = None
            try:
                hprinter = (
                    win32print.OpenPrinter(printer_name, defaults)
                    if defaults is not None
                    else win32print.OpenPrinter(printer_name)
                )
                target_id = spooler_job_id
                if target_id is None and doc_name:
                    for job in win32print.EnumJobs(hprinter, 0, 127, 2):
                        if job.get("pDocument") == doc_name:
                            target_id = int(job["JobId"])
                            break
                if target_id is None:
                    return True
                win32print.SetJob(hprinter, int(target_id), 0, None, win32print.JOB_CONTROL_DELETE)
                return True
            except _WIN32_ERRORS:
                continue
            finally:
                if hprinter is not None:
                    try:
                        win32print.ClosePrinter(hprinter)
                    except _WIN32_ERRORS:
                        pass
        return False


print_worker = PrintWorker()
