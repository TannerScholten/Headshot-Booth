"""
Decoupled Background Zenfolio Sync Worker for Party Print Booth.

Design guarantees:
- Runs in a single daemon thread completely decoupled from Lightroom ingest,
  Pillow compositing, and Canon SELPHY CP1500 printing.
- Only uploads operator-confirmed jobs (`zenfolio_status = 'pending'` and
  `print_status NOT IN ('pending_copies', 'discarded')`).
- Parks cleanly as `state="not_configured"` when placeholder credentials are
  present so dry-run / offline booths never spam Zenfolio auth endpoints.
- Exponential backoff (5s -> 10s -> 20s -> 40s -> 60s cap +/- 15% jitter) on
  transient offline/network errors; keeps jobs `pending` so the backlog
  auto-drains as soon as venue Wi-Fi or hotspot reconnects.
- Idempotent partial-upload tracking when `upload_variant == "both"`.
- Live Sync On/Off toggle persisted in SQLite `booth_state.zenfolio_enabled`
  and instant manual `Retry Failed` wakeup via `threading.Event`.
"""

from __future__ import annotations

import logging
import random
import threading
import time
from typing import Any, Dict, Optional

from src import db
from src.config import config
from src.zenfolio_client import (
    ZenfolioAuthError,
    ZenfolioClient,
    ZenfolioPermanentError,
    ZenfolioTransientError,
    zenfolio_client,
)

logger = logging.getLogger("party_booth.zenfolio_worker")


class ZenfolioWorker:
    """Single-thread background Zenfolio gallery uploader with backoff."""

    BASE_BACKOFF_SECONDS = 5.0
    MAX_BACKOFF_SECONDS = 60.0
    AUTH_BACKOFF_SECONDS = 60.0
    IDLE_POLL_SECONDS = 2.0
    NOT_CONFIGURED_POLL_SECONDS = 5.0

    def __init__(self, client: Optional[ZenfolioClient] = None) -> None:
        self.client: ZenfolioClient = client or zenfolio_client
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._lock = threading.Lock()

        self._running: bool = False
        self._state: str = "idle"
        self._online: bool = True
        self._consecutive_failures: int = 0
        self._next_retry_at: Optional[float] = None
        self._last_error: Optional[str] = None
        self._current_job_id: Optional[int] = None
        self._gallery_id: Optional[int] = None
        self._gallery_title: Optional[str] = None
        self._gallery_url: Optional[str] = None
        self._resolved_page_url: str = ""

    # --- Lifecycle & external controls ---

    def start(self) -> None:
        with self._lock:
            if self._running and self._thread and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._wake_event.clear()
            self._running = True

        try:
            recovered = db.recover_orphaned_zenfolio_jobs()
            if recovered:
                logger.info("Recovered %d orphaned Zenfolio uploading job(s)", recovered)
        except Exception as exc:
            logger.warning("Failed to recover orphaned Zenfolio jobs: %s", exc)

        self._thread = threading.Thread(
            target=self._run_loop,
            name="zenfolio-worker",
            daemon=True,
        )
        self._thread.start()
        logger.info("Zenfolio background worker started")

    def stop(self, timeout: float = 10.0) -> None:
        with self._lock:
            self._running = False
        self._stop_event.set()
        self._wake_event.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=timeout)
        self._thread = None
        logger.info("Zenfolio background worker stopped")

    def wake(self) -> None:
        """Wake the worker immediately (does not clear an active backoff timer)."""
        self._wake_event.set()

    def set_enabled(self, enabled: bool) -> Dict[str, Any]:
        """Persist live Sync On/Off toggle in SQLite and wake worker."""
        db.set_zenfolio_enabled(bool(enabled))
        with self._lock:
            if enabled:
                self._consecutive_failures = 0
                self._next_retry_at = None
                if self._state in ("disabled", "offline_backoff", "auth_error"):
                    self._last_error = None
            else:
                self._next_retry_at = None
                if self._current_job_id is None:
                    self._state = "disabled"
        self._wake_event.set()
        return self.get_status()

    def retry_failed(self) -> int:
        """Reset all failed Zenfolio jobs back to pending and wake immediately."""
        count = db.retry_failed_zenfolio_jobs()
        with self._lock:
            self._consecutive_failures = 0
            self._next_retry_at = None
            self._last_error = None
        self._wake_event.set()
        return count

    def get_status(self) -> Dict[str, Any]:
        """Return a HUD-ready snapshot of Zenfolio sync state and queue counts."""
        try:
            booth_state = db.get_booth_state()
            enabled = bool(booth_state.get("zenfolio_enabled", 1))
        except Exception:
            enabled = bool(config.zenfolio_enabled_default)

        try:
            raw_counts = db.get_zenfolio_counts() or {}
        except Exception:
            raw_counts = {}

        counts = {
            "pending": int(raw_counts.get("pending", 0)),
            "uploading": int(raw_counts.get("uploading", 0)),
            "uploaded": int(raw_counts.get("uploaded", 0)),
            "failed": int(raw_counts.get("failed", 0)),
            "skipped": int(raw_counts.get("skipped", 0)),
        }

        configured = self.client.is_configured()
        cached = self.client.cached_target

        with self._lock:
            state = self._state
            if not enabled and self._current_job_id is None:
                state = "disabled"
            elif enabled and not configured and self._current_job_id is None:
                state = "not_configured"

            next_retry_in: Optional[int] = None
            if self._next_retry_at is not None:
                remaining = self._next_retry_at - time.monotonic()
                if remaining > 0:
                    next_retry_in = max(1, int(round(remaining)))

            gallery_id = (
                cached.gallery_id
                if cached is not None
                else (self._gallery_id or config.zenfolio_gallery_id)
            )
            gallery_title = (
                cached.title if cached is not None else self._gallery_title
            )
            gallery_url = (
                (cached.page_url if cached and cached.page_url else None)
                or self._gallery_url
                or config.zenfolio_gallery_url
            )
            resolved_page_url = (
                (cached.page_url if cached and cached.page_url else "")
                or self._resolved_page_url
            )
            configured_public_url = str(
                getattr(config, "zenfolio_public_gallery_url", "")
                or config.zenfolio_config.get("public_gallery_url", "")
                or ""
            ).strip()
            public_gallery_url = ZenfolioClient.derive_public_gallery_url(
                configured_url=config.zenfolio_gallery_url,
                resolved_page_url=resolved_page_url,
                configured_public_url=configured_public_url,
            )

            return {
                "enabled": enabled,
                "configured": configured,
                "state": state,
                "online": self._online,
                "gallery_id": gallery_id,
                "gallery_title": gallery_title,
                "gallery_url": gallery_url,
                "public_gallery_url": public_gallery_url,
                "upload_variant": config.zenfolio_upload_variant,
                "upload_filename_prefix": getattr(
                    config, "zenfolio_upload_filename_prefix", "Plaid_Holiday_Party"
                ),
                "current_job_id": self._current_job_id,
                "counts": counts,
                "last_error": self._last_error,
                "next_retry_in_seconds": next_retry_in,
            }

    # --- Internal loop & backoff ---

    def compute_backoff_seconds(self, consecutive_failures: int) -> float:
        exponent = max(0, int(consecutive_failures) - 1)
        base = min(self.MAX_BACKOFF_SECONDS, self.BASE_BACKOFF_SECONDS * (2 ** exponent))
        jitter = random.uniform(0.85, 1.15)
        return min(self.MAX_BACKOFF_SECONDS, round(base * jitter, 2))

    def _wait(self, seconds: float) -> None:
        if seconds <= 0 or self._stop_event.is_set():
            return
        self._wake_event.wait(timeout=seconds)
        if not self._stop_event.is_set():
            self._wake_event.clear()

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                booth_state = db.get_booth_state()
                enabled = bool(booth_state.get("zenfolio_enabled", 1))
            except Exception as exc:
                logger.warning("Zenfolio worker failed reading booth_state: %s", exc)
                self._wait(self.IDLE_POLL_SECONDS)
                continue

            if not enabled:
                with self._lock:
                    self._state = "disabled"
                    self._current_job_id = None
                    self._next_retry_at = None
                self._wait(self.IDLE_POLL_SECONDS)
                continue

            if not self.client.is_configured():
                with self._lock:
                    self._state = "not_configured"
                    self._current_job_id = None
                    self._next_retry_at = None
                    self._last_error = "Zenfolio credentials not configured in config.json"
                self._wait(self.NOT_CONFIGURED_POLL_SECONDS)
                continue

            # Respect active backoff window (wakes early only on stop/toggle/retry)
            with self._lock:
                next_retry_at = self._next_retry_at
            if next_retry_at is not None:
                remaining = next_retry_at - time.monotonic()
                if remaining > 0:
                    self._wait(min(remaining, 2.0))
                    continue
                with self._lock:
                    self._next_retry_at = None

            try:
                job = db.claim_next_zenfolio_job()
            except Exception as exc:
                logger.warning("Zenfolio worker failed claiming next job: %s", exc)
                self._wait(self.IDLE_POLL_SECONDS)
                continue

            if not job:
                with self._lock:
                    self._state = "idle"
                    self._current_job_id = None
                self._wait(self.IDLE_POLL_SECONDS)
                continue

            self._process_job(job)

    def _process_job(self, job: Dict[str, Any]) -> None:
        job_id = int(job["id"])
        job_number = job.get("job_number", job_id)
        seq_num = int(job.get("upload_number") or job.get("job_number") or job_id)
        prefix = getattr(
            config, "zenfolio_upload_filename_prefix", "Plaid_Holiday_Party"
        )
        job_mode = str(job.get("job_mode") or "booth").strip().lower()
        effective_variant = (
            job.get("upload_variant_override")
            or config.zenfolio_upload_variant
            or "framed"
        ).strip().lower()
        if effective_variant not in ("framed", "original", "both"):
            effective_variant = "framed"

        with self._lock:
            self._state = "uploading"
            self._current_job_id = job_id

        try:
            framed_id: Optional[int] = job.get("zenfolio_photo_id")
            original_id: Optional[int] = job.get("zenfolio_original_photo_id")

            if effective_variant == "framed":
                remote_name = ZenfolioClient.build_sequential_remote_filename(
                    prefix, seq_num, suffix=""
                )
                framed_id = self.client.upload_photo(job["framed_path"], filename=remote_name)
                db.mark_zenfolio_uploaded(job_id, photo_id=framed_id)

            elif effective_variant == "original":
                remote_name = ZenfolioClient.build_sequential_remote_filename(
                    prefix, seq_num, suffix=""
                )
                original_id = self.client.upload_photo(
                    job["original_path"], filename=remote_name
                )
                db.mark_zenfolio_uploaded(
                    job_id, photo_id=original_id, original_photo_id=original_id
                )

            else:  # effective_variant == "both"
                if not framed_id:
                    framed_name = ZenfolioClient.build_sequential_remote_filename(
                        prefix, seq_num, suffix=""
                    )
                    framed_id = self.client.upload_photo(
                        job["framed_path"], filename=framed_name
                    )
                    db.save_zenfolio_partial_id(job_id, framed_photo_id=framed_id)

                if not original_id:
                    orig_name = ZenfolioClient.build_sequential_remote_filename(
                        prefix, seq_num, suffix="_original"
                    )
                    original_id = self.client.upload_photo(
                        job["original_path"], filename=orig_name
                    )
                    db.save_zenfolio_partial_id(job_id, original_photo_id=original_id)

                db.mark_zenfolio_uploaded(
                    job_id, photo_id=framed_id, original_photo_id=original_id
                )

            cached = self.client.cached_target
            with self._lock:
                self._consecutive_failures = 0
                self._online = True
                self._last_error = None
                self._next_retry_at = None
                self._current_job_id = None
                self._state = "idle"
                if cached is not None:
                    self._gallery_id = cached.gallery_id
                    self._gallery_title = cached.title
                    self._gallery_url = cached.page_url or config.zenfolio_gallery_url
                    if cached.page_url:
                        self._resolved_page_url = cached.page_url

            logger.info(
                "Uploaded job #%s (seq #%03d, %s/%s) to Zenfolio (framed_id=%s, original_id=%s)",
                job_number,
                seq_num,
                job_mode,
                effective_variant,
                framed_id,
                original_id,
            )

        except ZenfolioAuthError as exc:
            err = str(exc)
            logger.error("Zenfolio auth/config error on job #%s: %s", job_number, err)
            db.requeue_zenfolio_transient(job_id, err)
            with self._lock:
                self._state = "auth_error"
                self._online = False
                self._last_error = err
                self._current_job_id = None
                self._next_retry_at = time.monotonic() + self.AUTH_BACKOFF_SECONDS

        except ZenfolioTransientError as exc:
            err = str(exc)
            db.requeue_zenfolio_transient(job_id, err)
            with self._lock:
                self._consecutive_failures += 1
                delay = self.compute_backoff_seconds(self._consecutive_failures)
                self._state = "offline_backoff"
                self._online = False
                self._last_error = err
                self._current_job_id = None
                self._next_retry_at = time.monotonic() + delay
            logger.warning(
                "Zenfolio offline/transient error on job #%s (attempt #%d, backoff %.1fs): %s",
                job_number,
                self._consecutive_failures,
                delay,
                err,
            )

        except ZenfolioPermanentError as exc:
            err = str(exc)
            logger.error("Zenfolio permanent error on job #%s: %s", job_number, err)
            db.mark_zenfolio_failed(job_id, err)
            with self._lock:
                self._last_error = err
                self._current_job_id = None
                self._state = "idle"

        except Exception as exc:
            err = f"Unexpected Zenfolio upload error: {exc}"
            logger.exception("Unexpected error uploading job #%s", job_number)
            try:
                db.increment_zenfolio_attempts(job_id, err)
            except Exception:
                db.mark_zenfolio_failed(job_id, err)
            with self._lock:
                self._last_error = err
                self._current_job_id = None
                self._state = "offline_backoff"
                self._next_retry_at = time.monotonic() + self.BASE_BACKOFF_SECONDS


# Global singleton worker
zenfolio_worker = ZenfolioWorker()
