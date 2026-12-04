import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional, Tuple

from src.config import config

CONSUMABLES_PAUSE_REASONS = frozenset({"tray_empty", "ribbon_empty", "tray_and_ribbon_empty"})
AUTO_RESUMABLE_PAUSE_REASONS = frozenset(
    {
        "tray_empty",
        "ribbon_empty",
        "tray_and_ribbon_empty",
        "printer_error",
        "crash_recovery",
        "",
    }
)
MAX_ZENFOLIO_ATTEMPTS = 3


def utc_now_iso() -> str:
    """Returns current UTC timestamp in ISO-8601 format (YYYY-MM-DDTHH:MM:SSZ)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _consumables_pause_reason(tray_remaining: int, ribbon_remaining: int) -> str:
    if tray_remaining <= 0 and ribbon_remaining <= 0:
        return "tray_and_ribbon_empty"
    if tray_remaining <= 0:
        return "tray_empty"
    if ribbon_remaining <= 0:
        return "ribbon_empty"
    return ""


def _row_to_booth_state(row: sqlite3.Row) -> Dict[str, Any]:
    data = dict(row)
    data["queue_paused"] = bool(data["queue_paused"])
    data["zenfolio_enabled"] = bool(data["zenfolio_enabled"])
    return data


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    """Yields a SQLite connection with explicit close on exit.

    Uses isolation_level=None (autocommit) so BEGIN IMMEDIATE transactions
    and PRAGMA statements execute without implicit transaction conflicts.
    """
    db_path = config.database_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("PRAGMA synchronous = NORMAL")
        yield conn
    finally:
        conn.close()


@contextmanager
def _immediate_tx(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Acquires an exclusive SQLite write lock up front (BEGIN IMMEDIATE)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def init_db() -> None:
    """Explicitly initializes tables, indexes, journal mode, and singleton booth_state."""
    with get_connection() as conn:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.OperationalError:
            # Fallback for virtual filesystems (e.g., Google Drive streaming mounts)
            conn.execute("PRAGMA journal_mode = TRUNCATE")

        with _immediate_tx(conn):
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS print_jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_number INTEGER NOT NULL UNIQUE,
                    filename TEXT NOT NULL,
                    original_path TEXT NOT NULL,
                    framed_path TEXT NOT NULL,
                    orientation TEXT NOT NULL DEFAULT 'landscape',
                    copies_requested INTEGER NOT NULL DEFAULT 0,
                    copies_printed INTEGER NOT NULL DEFAULT 0,
                    print_status TEXT NOT NULL DEFAULT 'pending_copies',
                    zenfolio_status TEXT NOT NULL DEFAULT 'skipped',
                    zenfolio_photo_id INTEGER,
                    zenfolio_original_photo_id INTEGER,
                    zenfolio_attempts INTEGER NOT NULL DEFAULT 0,
                    zenfolio_error TEXT,
                    error_message TEXT,
                    label TEXT NOT NULL DEFAULT '',
                    job_mode TEXT NOT NULL DEFAULT 'booth',
                    upload_variant_override TEXT DEFAULT NULL,
                    rating INTEGER NOT NULL DEFAULT 0,
                    upload_number INTEGER DEFAULT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            existing_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(print_jobs)").fetchall()
            }
            if "job_mode" not in existing_cols:
                conn.execute(
                    "ALTER TABLE print_jobs ADD COLUMN job_mode TEXT NOT NULL DEFAULT 'booth'"
                )
            if "upload_variant_override" not in existing_cols:
                conn.execute(
                    "ALTER TABLE print_jobs ADD COLUMN upload_variant_override TEXT DEFAULT NULL"
                )
            if "rating" not in existing_cols:
                conn.execute(
                    "ALTER TABLE print_jobs ADD COLUMN rating INTEGER NOT NULL DEFAULT 0"
                )
            if "upload_number" not in existing_cols:
                conn.execute(
                    "ALTER TABLE print_jobs ADD COLUMN upload_number INTEGER DEFAULT NULL"
                )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_print_jobs_print_status_id
                ON print_jobs (print_status, id)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_print_jobs_zenfolio_status_id
                ON print_jobs (zenfolio_status, id)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_print_jobs_upload_number
                ON print_jobs (upload_number)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS booth_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    tray_remaining INTEGER NOT NULL DEFAULT 18,
                    ribbon_remaining INTEGER NOT NULL DEFAULT 54,
                    total_prints_tonight INTEGER NOT NULL DEFAULT 0,
                    queue_paused INTEGER NOT NULL DEFAULT 0,
                    pause_reason TEXT NOT NULL DEFAULT '',
                    zenfolio_enabled INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS job_sequences (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    last_job_number INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS upload_sequences (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    last_upload_number INTEGER NOT NULL DEFAULT 0
                )
                """
            )

            now = utc_now_iso()
            conn.execute(
                """
                INSERT OR IGNORE INTO booth_state (
                    id, tray_remaining, ribbon_remaining, total_prints_tonight,
                    queue_paused, pause_reason, zenfolio_enabled, updated_at
                ) VALUES (1, ?, ?, 0, 0, '', ?, ?)
                """,
                (
                    config.tray_capacity,
                    config.ribbon_capacity,
                    1 if config.zenfolio_enabled_default else 0,
                    now,
                ),
            )
            conn.execute(
                "INSERT OR IGNORE INTO job_sequences (id, last_job_number) VALUES (1, 0)"
            )
            conn.execute(
                "INSERT OR IGNORE INTO upload_sequences (id, last_upload_number) VALUES (1, 0)"
            )


def _fetch_booth_state_tx(conn: sqlite3.Connection) -> Dict[str, Any]:
    row = conn.execute("SELECT * FROM booth_state WHERE id = 1").fetchone()
    if row is None:
        now = utc_now_iso()
        conn.execute(
            """
            INSERT INTO booth_state (
                id, tray_remaining, ribbon_remaining, total_prints_tonight,
                queue_paused, pause_reason, zenfolio_enabled, updated_at
            ) VALUES (1, ?, ?, 0, 0, '', ?, ?)
            """,
            (
                config.tray_capacity,
                config.ribbon_capacity,
                1 if config.zenfolio_enabled_default else 0,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM booth_state WHERE id = 1").fetchone()
    return _row_to_booth_state(row)


def _requeue_paused_jobs_tx(conn: sqlite3.Connection, now: str) -> None:
    conn.execute(
        """
        UPDATE print_jobs
        SET print_status = 'queued', error_message = NULL, updated_at = ?
        WHERE print_status IN ('paused', 'failed')
          AND copies_printed < copies_requested
        """,
        (now,),
    )


# --- Job Creation & Queries ---


def allocate_next_job_number() -> int:
    """Atomically allocates a strictly increasing job_number across concurrent ingests."""
    with get_connection() as conn:
        with _immediate_tx(conn):
            seq_row = conn.execute(
                "SELECT last_job_number FROM job_sequences WHERE id = 1"
            ).fetchone()
            seq_val = int(seq_row["last_job_number"]) if seq_row else 0
            max_row = conn.execute(
                "SELECT COALESCE(MAX(job_number), 0) AS max_jn FROM print_jobs"
            ).fetchone()
            max_jn = int(max_row["max_jn"]) if max_row else 0
            next_num = max(seq_val, max_jn) + 1
            conn.execute(
                """
                INSERT INTO job_sequences (id, last_job_number)
                VALUES (1, ?)
                ON CONFLICT(id) DO UPDATE SET last_job_number = excluded.last_job_number
                """,
                (next_num,),
            )
            return next_num


def _allocate_next_upload_number_tx(conn: sqlite3.Connection) -> int:
    """Atomically allocates the next sequential gallery upload number inside an active BEGIN IMMEDIATE tx."""
    seq_row = conn.execute(
        "SELECT last_upload_number FROM upload_sequences WHERE id = 1"
    ).fetchone()
    seq_val = int(seq_row["last_upload_number"]) if seq_row else 0
    max_row = conn.execute(
        "SELECT COALESCE(MAX(upload_number), 0) AS max_un FROM print_jobs"
    ).fetchone()
    max_un = int(max_row["max_un"]) if max_row else 0
    next_num = max(seq_val, max_un) + 1
    conn.execute(
        """
        INSERT INTO upload_sequences (id, last_upload_number)
        VALUES (1, ?)
        ON CONFLICT(id) DO UPDATE SET last_upload_number = excluded.last_upload_number
        """,
        (next_num,),
    )
    return next_num


def create_print_job(
    job_number: int,
    filename: str,
    original_path: str,
    framed_path: str,
    orientation: str = "landscape",
    label: str = "",
    auto_confirm_digital: bool = False,
    job_mode: str = "booth",
    upload_variant_override: Optional[str] = None,
    rating: int = 0,
) -> Dict[str, Any]:
    """Inserts a newly ingested keeper (awaiting copies or auto-confirmed Digital/Roaming)."""
    now = utc_now_iso()
    clean_orientation = "portrait" if str(orientation).lower() == "portrait" else "landscape"
    clean_label = (label or "").strip()
    clean_mode = (job_mode or "booth").strip().lower() or "booth"
    clean_variant: Optional[str] = None
    if upload_variant_override is not None and str(upload_variant_override).strip():
        clean_variant = str(upload_variant_override).strip().lower()
    try:
        clean_rating = max(0, min(5, int(rating or 0)))
    except (TypeError, ValueError):
        clean_rating = 0
    print_status = "completed" if auto_confirm_digital else "pending_copies"
    zenfolio_status = "pending" if auto_confirm_digital else "skipped"
    with get_connection() as conn:
        with _immediate_tx(conn):
            upload_num = _allocate_next_upload_number_tx(conn) if auto_confirm_digital else None
            cur = conn.execute(
                """
                INSERT INTO print_jobs (
                    job_number, filename, original_path, framed_path, orientation,
                    copies_requested, copies_printed, print_status, zenfolio_status,
                    label, job_mode, upload_variant_override, rating, upload_number,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(job_number),
                    filename,
                    str(original_path),
                    str(framed_path),
                    clean_orientation,
                    print_status,
                    zenfolio_status,
                    clean_label,
                    clean_mode,
                    clean_variant,
                    clean_rating,
                    upload_num,
                    now,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO job_sequences (id, last_job_number)
                VALUES (1, ?)
                ON CONFLICT(id) DO UPDATE SET
                    last_job_number = MAX(job_sequences.last_job_number, excluded.last_job_number)
                """,
                (int(job_number),),
            )
            row = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return dict(row)


def get_job(job_id: int) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM print_jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None


def list_jobs(limit: int = 100, include_discarded: bool = False) -> List[Dict[str, Any]]:
    """Lists jobs with active prints pinned at top so Digital-Only uploads never bury queued prints."""
    where_clause = "" if include_discarded else "WHERE print_status != 'discarded'"
    sql = f"""
        SELECT * FROM print_jobs
        {where_clause}
        ORDER BY
            CASE
                WHEN print_status = 'printing' THEN 0
                WHEN print_status IN ('queued', 'paused') THEN 1
                WHEN print_status = 'failed' THEN 2
                ELSE 3
            END ASC,
            CASE
                WHEN print_status IN ('printing', 'queued', 'paused') THEN id
                ELSE -id
            END ASC
        LIMIT ?
    """
    with get_connection() as conn:
        rows = conn.execute(sql, (int(limit),)).fetchall()
        return [dict(r) for r in rows]


def get_pending_copies_jobs() -> List[Dict[str, Any]]:
    """Returns unconfirmed keepers waiting for operator copy count in FIFO order."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT * FROM print_jobs
            WHERE print_status = 'pending_copies'
            ORDER BY id ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]


# --- Operator Job Mutations ---


def confirm_job(
    job_id: int, copies: int, label: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """Confirms a pending_copies job for 0 (Digital Only) or 1..6 prints and queues Zenfolio sync."""
    copies_int = int(copies)
    if copies_int < 0 or copies_int > 6:
        raise ValueError("copies must be between 0 and 6")

    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            row = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if row is None:
                return None
            if row["print_status"] != "pending_copies":
                raise ValueError(
                    f"Job #{row['job_number']} is '{row['print_status']}' and cannot be confirmed"
                )

            new_print_status = "completed" if copies_int == 0 else "queued"
            new_label = row["label"] if label is None else label.strip()
            upload_num = (
                int(row["upload_number"])
                if row["upload_number"] is not None
                else _allocate_next_upload_number_tx(conn)
            )
            conn.execute(
                """
                UPDATE print_jobs
                SET copies_requested = ?,
                    print_status = ?,
                    zenfolio_status = 'pending',
                    upload_number = ?,
                    label = ?,
                    error_message = NULL,
                    updated_at = ?
                WHERE id = ?
                """,
                (copies_int, new_print_status, upload_num, new_label, now, job_id),
            )
            updated = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            return dict(updated)


def confirm_group_burst(
    primary_job_id: int,
    copies: int,
    digital_only_job_ids: Optional[List[int]] = None,
    label: Optional[str] = None,
) -> Dict[str, Any]:
    """Atomically confirms one primary keeper (0..6 copies) and marks sibling keepers Digital Only."""
    copies_int = int(copies)
    if copies_int < 0 or copies_int > 6:
        raise ValueError("copies must be between 0 and 6")

    now = utc_now_iso()
    clean_label = label.strip() if label is not None else None
    with get_connection() as conn:
        with _immediate_tx(conn):
            primary_row = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (primary_job_id,)
            ).fetchone()
            if primary_row is None:
                return {"primary_job": None, "digital_jobs": []}
            if primary_row["print_status"] != "pending_copies":
                raise ValueError(
                    f"Job #{primary_row['job_number']} is '{primary_row['print_status']}' and cannot be confirmed"
                )

            sibling_rows: List[sqlite3.Row] = []
            seen = {int(primary_job_id)}
            for raw_jid in digital_only_job_ids or []:
                jid = int(raw_jid)
                if jid in seen:
                    continue
                seen.add(jid)
                row = conn.execute(
                    "SELECT * FROM print_jobs WHERE id = ?", (jid,)
                ).fetchone()
                if row is not None and row["print_status"] == "pending_copies":
                    sibling_rows.append(row)

            # Allocate sequential upload numbers in chronological id ASC order
            all_targets = sorted([primary_row, *sibling_rows], key=lambda r: int(r["id"]))
            assigned_upload_nums: Dict[int, int] = {}
            for target in all_targets:
                tid = int(target["id"])
                if target["upload_number"] is not None:
                    assigned_upload_nums[tid] = int(target["upload_number"])
                else:
                    assigned_upload_nums[tid] = _allocate_next_upload_number_tx(conn)

            primary_status = "completed" if copies_int == 0 else "queued"
            primary_label = primary_row["label"] if clean_label is None else clean_label
            conn.execute(
                """
                UPDATE print_jobs
                SET copies_requested = ?,
                    print_status = ?,
                    zenfolio_status = 'pending',
                    upload_number = ?,
                    label = ?,
                    error_message = NULL,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    copies_int,
                    primary_status,
                    assigned_upload_nums[int(primary_job_id)],
                    primary_label,
                    now,
                    primary_job_id,
                ),
            )
            primary_dict = dict(
                conn.execute(
                    "SELECT * FROM print_jobs WHERE id = ?", (primary_job_id,)
                ).fetchone()
            )

            digital_jobs: List[Dict[str, Any]] = []
            for row in sibling_rows:
                jid = int(row["id"])
                existing_label = (row["label"] or "").strip()
                eff_label = (
                    clean_label
                    if (clean_label and not existing_label)
                    else row["label"]
                )
                conn.execute(
                    """
                    UPDATE print_jobs
                    SET copies_requested = 0,
                        print_status = 'completed',
                        zenfolio_status = 'pending',
                        upload_number = ?,
                        label = ?,
                        error_message = NULL,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (assigned_upload_nums[jid], eff_label, now, jid),
                )
                updated_dig = conn.execute(
                    "SELECT * FROM print_jobs WHERE id = ?", (jid,)
                ).fetchone()
                digital_jobs.append(dict(updated_dig))

            return {"primary_job": primary_dict, "digital_jobs": digital_jobs}


def confirm_all_pending_digital(label: Optional[str] = None) -> List[Dict[str, Any]]:
    """Atomically confirms all pending_copies jobs as 0-copy Digital Only for Zenfolio upload."""
    now = utc_now_iso()
    clean_label = label.strip() if label is not None else ""
    with get_connection() as conn:
        with _immediate_tx(conn):
            rows = conn.execute(
                """
                SELECT * FROM print_jobs
                WHERE print_status = 'pending_copies'
                ORDER BY id ASC
                """
            ).fetchall()
            if not rows:
                return []

            updated_ids: List[int] = []
            for row in rows:
                jid = int(row["id"])
                upload_num = (
                    int(row["upload_number"])
                    if row["upload_number"] is not None
                    else _allocate_next_upload_number_tx(conn)
                )
                existing_label = (row["label"] or "").strip()
                eff_label = (
                    clean_label
                    if (clean_label and not existing_label)
                    else row["label"]
                )
                conn.execute(
                    """
                    UPDATE print_jobs
                    SET copies_requested = 0,
                        print_status = 'completed',
                        zenfolio_status = 'pending',
                        upload_number = ?,
                        label = ?,
                        error_message = NULL,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (upload_num, eff_label, now, jid),
                )
                updated_ids.append(jid)

            placeholders = ",".join("?" for _ in updated_ids)
            updated_rows = conn.execute(
                f"SELECT * FROM print_jobs WHERE id IN ({placeholders}) ORDER BY id ASC",
                tuple(updated_ids),
            ).fetchall()
            return [dict(r) for r in updated_rows]


def discard_job(job_id: int) -> Optional[Dict[str, Any]]:
    """Marks a keeper as discarded so it is neither printed nor uploaded to Zenfolio."""
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            row = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                """
                UPDATE print_jobs
                SET copies_requested = copies_printed,
                    print_status = 'discarded',
                    zenfolio_status = 'skipped',
                    updated_at = ?
                WHERE id = ?
                """,
                (now, job_id),
            )
            updated = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            return dict(updated)


def update_job_label(job_id: int, label: str) -> Optional[Dict[str, Any]]:
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            row = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE print_jobs SET label = ?, updated_at = ? WHERE id = ?",
                ((label or "").strip(), now, job_id),
            )
            updated = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            return dict(updated)


def reprint_job(job_id: int, additional_copies: int = 1) -> Optional[Dict[str, Any]]:
    """Adds additional print copies to a confirmed job and re-queues if finished/cancelled/failed."""
    add_int = int(additional_copies)
    if add_int < 1:
        raise ValueError("additional_copies must be at least 1")

    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            row = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if row is None:
                return None
            if row["print_status"] == "discarded":
                raise ValueError("Cannot reprint a discarded job")
            if row["print_status"] == "pending_copies":
                raise ValueError("Job must be confirmed before reprinting")

            new_requested = int(row["copies_requested"]) + add_int
            cur_status = row["print_status"]
            if cur_status in ("completed", "cancelled", "failed"):
                new_status = "queued"
            elif cur_status == "paused":
                state = _fetch_booth_state_tx(conn)
                new_status = "paused" if state["queue_paused"] else "queued"
            else:
                new_status = cur_status

            conn.execute(
                """
                UPDATE print_jobs
                SET copies_requested = ?,
                    print_status = ?,
                    error_message = NULL,
                    updated_at = ?
                WHERE id = ?
                """,
                (new_requested, new_status, now, job_id),
            )
            updated = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            return dict(updated)


def cancel_job(job_id: int) -> Optional[Dict[str, Any]]:
    """Cancels remaining copies of a job.

    - pending_copies -> discarded + zenfolio_status='skipped'
    - queued | paused | failed -> copies_requested=copies_printed, print_status='cancelled'
      (leaves zenfolio_status intact)
    - printing -> caps copies_requested to copies_printed + 1 so no further copies start;
      PrintWorker completes final status via mark_job_print_cancelled_unprinted() or
      record_copy_printed(..., cancelled=True).
    """
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            row = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if row is None:
                return None

            status = row["print_status"]
            if status == "pending_copies":
                conn.execute(
                    """
                    UPDATE print_jobs
                    SET copies_requested = 0,
                        print_status = 'discarded',
                        zenfolio_status = 'skipped',
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (now, job_id),
                )
            elif status in ("queued", "paused", "failed"):
                conn.execute(
                    """
                    UPDATE print_jobs
                    SET copies_requested = copies_printed,
                        print_status = 'cancelled',
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (now, job_id),
                )
            elif status == "printing":
                capped = min(int(row["copies_requested"]), int(row["copies_printed"]) + 1)
                conn.execute(
                    """
                    UPDATE print_jobs
                    SET copies_requested = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (capped, now, job_id),
                )

            updated = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            return dict(updated)


# --- Print Worker Operations ---


def recover_orphaned_print_jobs() -> int:
    """Recovers jobs left in 'printing' after a crash/restart and auto-pauses if interrupted."""
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            cur1 = conn.execute(
                """
                UPDATE print_jobs
                SET print_status = 'completed', updated_at = ?
                WHERE print_status = 'printing'
                  AND copies_printed >= copies_requested
                """,
                (now,),
            )
            cur2 = conn.execute(
                """
                UPDATE print_jobs
                SET print_status = 'queued', updated_at = ?
                WHERE print_status = 'printing'
                  AND copies_printed < copies_requested
                """,
                (now,),
            )
            if cur2.rowcount > 0:
                _fetch_booth_state_tx(conn)
                conn.execute(
                    """
                    UPDATE booth_state
                    SET queue_paused = 1, pause_reason = 'crash_recovery', updated_at = ?
                    WHERE id = 1
                    """,
                    (now,),
                )
            return int(cur1.rowcount) + int(cur2.rowcount)


def peek_next_printable_job() -> Optional[Dict[str, Any]]:
    """Returns the next job with remaining copies, prioritizing printing -> queued -> paused."""
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT * FROM print_jobs
            WHERE print_status IN ('queued', 'printing', 'paused')
              AND copies_printed < copies_requested
            ORDER BY CASE print_status
                WHEN 'printing' THEN 0
                WHEN 'queued' THEN 1
                ELSE 2
            END, id ASC
            LIMIT 1
            """
        ).fetchone()
        return dict(row) if row else None


def check_and_gate_consumables(job_id: int) -> Tuple[bool, str, Dict[str, Any]]:
    """Pre-copy atomic gate checking queue pause and tray/ribbon counts.

    Returns (can_print, reason, booth_state).
    """
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            state = _fetch_booth_state_tx(conn)
            job = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if job is None:
                return False, "job_not_found", state

            if job["print_status"] in ("cancelled", "discarded", "completed"):
                return False, f"job_{job['print_status']}", state

            if int(job["copies_printed"]) >= int(job["copies_requested"]):
                conn.execute(
                    "UPDATE print_jobs SET print_status = 'completed', updated_at = ? WHERE id = ?",
                    (now, job_id),
                )
                return False, "job_completed", state

            if state["queue_paused"]:
                if job["print_status"] == "printing":
                    conn.execute(
                        "UPDATE print_jobs SET print_status = 'paused', updated_at = ? WHERE id = ?",
                        (now, job_id),
                    )
                return False, state["pause_reason"] or "manual", state

            empty_reason = _consumables_pause_reason(
                int(state["tray_remaining"]), int(state["ribbon_remaining"])
            )
            if empty_reason:
                conn.execute(
                    """
                    UPDATE booth_state
                    SET queue_paused = 1, pause_reason = ?, updated_at = ?
                    WHERE id = 1
                    """,
                    (empty_reason, now),
                )
                conn.execute(
                    "UPDATE print_jobs SET print_status = 'paused', updated_at = ? WHERE id = ?",
                    (now, job_id),
                )
                state = _fetch_booth_state_tx(conn)
                return False, empty_reason, state

            conn.execute(
                """
                UPDATE print_jobs
                SET print_status = 'printing', error_message = NULL, updated_at = ?
                WHERE id = ?
                """,
                (now, job_id),
            )
            return True, "ok", state


def record_copy_printed(job_id: int, cancelled: bool = False) -> Dict[str, Any]:
    """Atomically commits 1 printed sheet, decrements tray/ribbon, and auto-pauses if depleted."""
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            job = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if job is None:
                raise ValueError(f"Job {job_id} not found")

            state = _fetch_booth_state_tx(conn)
            new_printed = int(job["copies_printed"]) + 1
            new_tray = max(0, int(state["tray_remaining"]) - 1)
            new_ribbon = max(0, int(state["ribbon_remaining"]) - 1)
            new_total = int(state["total_prints_tonight"]) + 1

            if cancelled:
                new_requested = new_printed
                new_status = "cancelled"
            else:
                new_requested = int(job["copies_requested"])
                new_status = "completed" if new_printed >= new_requested else "printing"

            empty_reason = _consumables_pause_reason(new_tray, new_ribbon)
            if empty_reason:
                new_paused = 1
                new_pause_reason = empty_reason
                if new_status == "printing":
                    new_status = "paused"
            else:
                new_paused = 1 if state["queue_paused"] else 0
                new_pause_reason = state["pause_reason"]
                if new_paused and new_status == "printing":
                    new_status = "paused"

            conn.execute(
                """
                UPDATE print_jobs
                SET copies_printed = ?,
                    copies_requested = ?,
                    print_status = ?,
                    error_message = NULL,
                    updated_at = ?
                WHERE id = ?
                """,
                (new_printed, new_requested, new_status, now, job_id),
            )
            conn.execute(
                """
                UPDATE booth_state
                SET tray_remaining = ?,
                    ribbon_remaining = ?,
                    total_prints_tonight = ?,
                    queue_paused = ?,
                    pause_reason = ?,
                    updated_at = ?
                WHERE id = 1
                """,
                (new_tray, new_ribbon, new_total, new_paused, new_pause_reason, now),
            )
            if empty_reason:
                conn.execute(
                    """
                    UPDATE print_jobs
                    SET print_status = 'paused', updated_at = ?
                    WHERE print_status = 'printing' AND id != ?
                    """,
                    (now, job_id),
                )

            updated_job = dict(
                conn.execute("SELECT * FROM print_jobs WHERE id = ?", (job_id,)).fetchone()
            )
            updated_state = _fetch_booth_state_tx(conn)
            return {"job": updated_job, "booth_state": updated_state}


def mark_job_print_cancelled_unprinted(job_id: int) -> Optional[Dict[str, Any]]:
    """Cancels a job aborted before hardware intake (0 sheets charged; Zenfolio intact)."""
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            row = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                """
                UPDATE print_jobs
                SET copies_requested = copies_printed,
                    print_status = 'cancelled',
                    updated_at = ?
                WHERE id = ?
                """,
                (now, job_id),
            )
            updated = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            return dict(updated)


def pause_on_printer_error(
    job_id: int, error_msg: str, fatal: bool = False
) -> Dict[str, Any]:
    """Pauses the queue with 'printer_error' and marks the active job paused or failed."""
    now = utc_now_iso()
    job_status = "failed" if fatal else "paused"
    with get_connection() as conn:
        with _immediate_tx(conn):
            _fetch_booth_state_tx(conn)
            conn.execute(
                """
                UPDATE print_jobs
                SET print_status = ?, error_message = ?, updated_at = ?
                WHERE id = ?
                """,
                (job_status, error_msg, now, job_id),
            )
            conn.execute(
                """
                UPDATE booth_state
                SET queue_paused = 1, pause_reason = 'printer_error', updated_at = ?
                WHERE id = 1
                """,
                (now,),
            )
            job_row = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            updated_job = dict(job_row) if job_row else None
            updated_state = _fetch_booth_state_tx(conn)
            return {"job": updated_job, "booth_state": updated_state}


# --- Booth State & Consumables ---


def get_booth_state() -> Dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM booth_state WHERE id = 1").fetchone()
        if row is None:
            with _immediate_tx(conn):
                return _fetch_booth_state_tx(conn)
        return _row_to_booth_state(row)


def set_queue_paused(paused: bool, reason: str = "manual") -> Dict[str, Any]:
    """Pauses or resumes the print queue. Rejects resume with ValueError if depleted."""
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            state = _fetch_booth_state_tx(conn)
            if paused:
                conn.execute(
                    """
                    UPDATE booth_state
                    SET queue_paused = 1, pause_reason = ?, updated_at = ?
                    WHERE id = 1
                    """,
                    (reason or "manual", now),
                )
            else:
                empty_reason = _consumables_pause_reason(
                    int(state["tray_remaining"]), int(state["ribbon_remaining"])
                )
                if empty_reason:
                    raise ValueError(
                        f"Cannot resume queue while consumables are empty ({empty_reason})"
                    )
                conn.execute(
                    """
                    UPDATE booth_state
                    SET queue_paused = 0, pause_reason = '', updated_at = ?
                    WHERE id = 1
                    """,
                    (now,),
                )
                _requeue_paused_jobs_tx(conn, now)
            return _fetch_booth_state_tx(conn)


def reload_tray(capacity: Optional[int] = None) -> Dict[str, Any]:
    """Resets tray_remaining and auto-resumes only if ribbon > 0 and not manually paused."""
    new_tray = config.tray_capacity if capacity is None else max(0, int(capacity))
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            state = _fetch_booth_state_tx(conn)
            ribbon = int(state["ribbon_remaining"])
            cur_paused = bool(state["queue_paused"])
            cur_reason = str(state["pause_reason"] or "")

            requeue = False
            if cur_paused and cur_reason == "manual":
                new_paused = 1
                new_reason = "manual"
            elif new_tray <= 0:
                new_paused = 1
                new_reason = _consumables_pause_reason(new_tray, ribbon)
            elif ribbon <= 0:
                new_paused = 1
                new_reason = "ribbon_empty"
            elif cur_reason in AUTO_RESUMABLE_PAUSE_REASONS:
                new_paused = 0
                new_reason = ""
                requeue = True
            else:
                new_paused = 1 if cur_paused else 0
                new_reason = cur_reason

            conn.execute(
                """
                UPDATE booth_state
                SET tray_remaining = ?, queue_paused = ?, pause_reason = ?, updated_at = ?
                WHERE id = 1
                """,
                (new_tray, new_paused, new_reason, now),
            )
            if requeue:
                _requeue_paused_jobs_tx(conn, now)
            return _fetch_booth_state_tx(conn)


def swap_ribbon(capacity: Optional[int] = None) -> Dict[str, Any]:
    """Resets ribbon_remaining and auto-resumes only if tray > 0 and not manually paused."""
    new_ribbon = config.ribbon_capacity if capacity is None else max(0, int(capacity))
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            state = _fetch_booth_state_tx(conn)
            tray = int(state["tray_remaining"])
            cur_paused = bool(state["queue_paused"])
            cur_reason = str(state["pause_reason"] or "")

            requeue = False
            if cur_paused and cur_reason == "manual":
                new_paused = 1
                new_reason = "manual"
            elif new_ribbon <= 0:
                new_paused = 1
                new_reason = _consumables_pause_reason(tray, new_ribbon)
            elif tray <= 0:
                new_paused = 1
                new_reason = "tray_empty"
            elif cur_reason in AUTO_RESUMABLE_PAUSE_REASONS:
                new_paused = 0
                new_reason = ""
                requeue = True
            else:
                new_paused = 1 if cur_paused else 0
                new_reason = cur_reason

            conn.execute(
                """
                UPDATE booth_state
                SET ribbon_remaining = ?, queue_paused = ?, pause_reason = ?, updated_at = ?
                WHERE id = 1
                """,
                (new_ribbon, new_paused, new_reason, now),
            )
            if requeue:
                _requeue_paused_jobs_tx(conn, now)
            return _fetch_booth_state_tx(conn)


def set_consumables(
    tray: Optional[int] = None, ribbon: Optional[int] = None
) -> Dict[str, Any]:
    """Manually sets tray_remaining and/or ribbon_remaining counts."""
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            state = _fetch_booth_state_tx(conn)
            new_tray = int(state["tray_remaining"]) if tray is None else max(0, int(tray))
            new_ribbon = int(state["ribbon_remaining"]) if ribbon is None else max(0, int(ribbon))
            cur_paused = bool(state["queue_paused"])
            cur_reason = str(state["pause_reason"] or "")

            requeue = False
            empty_reason = _consumables_pause_reason(new_tray, new_ribbon)
            if empty_reason:
                new_paused = 1
                new_reason = "manual" if (cur_paused and cur_reason == "manual") else empty_reason
            elif cur_paused and cur_reason in CONSUMABLES_PAUSE_REASONS:
                new_paused = 0
                new_reason = ""
                requeue = True
            else:
                new_paused = 1 if cur_paused else 0
                new_reason = cur_reason

            conn.execute(
                """
                UPDATE booth_state
                SET tray_remaining = ?, ribbon_remaining = ?,
                    queue_paused = ?, pause_reason = ?, updated_at = ?
                WHERE id = 1
                """,
                (new_tray, new_ribbon, new_paused, new_reason, now),
            )
            if requeue:
                _requeue_paused_jobs_tx(conn, now)
            return _fetch_booth_state_tx(conn)


def reset_event_session() -> Dict[str, Any]:
    """Resets booth consumables and tonight's print counter for a new event."""
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            _fetch_booth_state_tx(conn)
            conn.execute(
                """
                UPDATE booth_state
                SET tray_remaining = ?,
                    ribbon_remaining = ?,
                    total_prints_tonight = 0,
                    queue_paused = 0,
                    pause_reason = '',
                    updated_at = ?
                WHERE id = 1
                """,
                (config.tray_capacity, config.ribbon_capacity, now),
            )
            return _fetch_booth_state_tx(conn)


# --- Zenfolio Worker Operations ---


def recover_orphaned_zenfolio_jobs() -> int:
    """Resets jobs left in 'uploading' after a crash/restart back to 'pending'."""
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            cur = conn.execute(
                """
                UPDATE print_jobs
                SET zenfolio_status = 'pending', updated_at = ?
                WHERE zenfolio_status = 'uploading'
                """,
                (now,),
            )
            return int(cur.rowcount)


def claim_next_zenfolio_job() -> Optional[Dict[str, Any]]:
    """Atomically claims the oldest confirmed job pending Zenfolio upload."""
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            row = conn.execute(
                """
                SELECT * FROM print_jobs
                WHERE zenfolio_status = 'pending'
                  AND print_status NOT IN ('pending_copies', 'discarded')
                ORDER BY COALESCE(upload_number, id) ASC, id ASC
                LIMIT 1
                """
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                """
                UPDATE print_jobs
                SET zenfolio_status = 'uploading', updated_at = ?
                WHERE id = ?
                """,
                (now, row["id"]),
            )
            updated = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (row["id"],)
            ).fetchone()
            return dict(updated)


def save_zenfolio_partial_id(
    job_id: int,
    framed_photo_id: Optional[int] = None,
    original_photo_id: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """Persists partial Zenfolio photo IDs for idempotent retry when upload_variant=='both'."""
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            row = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if row is None:
                return None

            new_framed_id = (
                int(framed_photo_id)
                if framed_photo_id is not None
                else row["zenfolio_photo_id"]
            )
            new_orig_id = (
                int(original_photo_id)
                if original_photo_id is not None
                else row["zenfolio_original_photo_id"]
            )
            conn.execute(
                """
                UPDATE print_jobs
                SET zenfolio_photo_id = ?,
                    zenfolio_original_photo_id = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (new_framed_id, new_orig_id, now, job_id),
            )
            updated = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            return dict(updated)


def mark_zenfolio_uploaded(
    job_id: int,
    photo_id: Optional[int],
    original_photo_id: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """Marks a job uploaded to Zenfolio and clears any prior upload error."""
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            row = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if row is None:
                return None

            final_photo_id = (
                int(photo_id) if photo_id is not None else row["zenfolio_photo_id"]
            )
            final_orig_id = (
                int(original_photo_id)
                if original_photo_id is not None
                else row["zenfolio_original_photo_id"]
            )
            conn.execute(
                """
                UPDATE print_jobs
                SET zenfolio_status = 'uploaded',
                    zenfolio_photo_id = ?,
                    zenfolio_original_photo_id = ?,
                    zenfolio_error = NULL,
                    updated_at = ?
                WHERE id = ?
                """,
                (final_photo_id, final_orig_id, now, job_id),
            )
            updated = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            return dict(updated)


def requeue_zenfolio_transient(job_id: int, error_msg: str) -> Optional[Dict[str, Any]]:
    """Returns a job to 'pending' on transient network/offline error without burning attempts."""
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            row = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                """
                UPDATE print_jobs
                SET zenfolio_status = 'pending',
                    zenfolio_error = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (error_msg, now, job_id),
            )
            updated = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            return dict(updated)


def increment_zenfolio_attempts(job_id: int, error_msg: str) -> int:
    """Increments zenfolio_attempts; resets to 'pending' or marks 'failed' at >= 3 attempts."""
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            row = conn.execute(
                "SELECT zenfolio_attempts FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if row is None:
                return 0
            attempts = int(row["zenfolio_attempts"]) + 1
            new_status = "failed" if attempts >= MAX_ZENFOLIO_ATTEMPTS else "pending"
            conn.execute(
                """
                UPDATE print_jobs
                SET zenfolio_attempts = ?,
                    zenfolio_status = ?,
                    zenfolio_error = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (attempts, new_status, error_msg, now, job_id),
            )
            return attempts


def mark_zenfolio_failed(job_id: int, error_msg: str) -> Optional[Dict[str, Any]]:
    """Marks a job permanently failed for Zenfolio upload (operator can still Retry Failed)."""
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            row = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                """
                UPDATE print_jobs
                SET zenfolio_status = 'failed',
                    zenfolio_error = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (error_msg, now, job_id),
            )
            updated = conn.execute(
                "SELECT * FROM print_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            return dict(updated)


def retry_failed_zenfolio_jobs() -> int:
    """Resets all failed Zenfolio jobs back to 'pending' and clears attempt counters."""
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            cur = conn.execute(
                """
                UPDATE print_jobs
                SET zenfolio_status = 'pending',
                    zenfolio_attempts = 0,
                    zenfolio_error = NULL,
                    updated_at = ?
                WHERE zenfolio_status = 'failed'
                  AND print_status NOT IN ('pending_copies', 'discarded')
                """,
                (now,),
            )
            return int(cur.rowcount)


def set_zenfolio_enabled(enabled: bool) -> Dict[str, Any]:
    now = utc_now_iso()
    with get_connection() as conn:
        with _immediate_tx(conn):
            _fetch_booth_state_tx(conn)
            conn.execute(
                """
                UPDATE booth_state
                SET zenfolio_enabled = ?, updated_at = ?
                WHERE id = 1
                """,
                (1 if enabled else 0, now),
            )
            return _fetch_booth_state_tx(conn)


def get_zenfolio_counts() -> Dict[str, int]:
    """Returns counts of confirmed/discarded jobs by zenfolio_status."""
    counts = {
        "pending": 0,
        "uploading": 0,
        "uploaded": 0,
        "failed": 0,
        "skipped": 0,
    }
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT zenfolio_status, COUNT(*) AS cnt
            FROM print_jobs
            WHERE print_status != 'pending_copies'
            GROUP BY zenfolio_status
            """
        ).fetchall()
        for r in rows:
            status = r["zenfolio_status"]
            if status in counts:
                counts[status] = int(r["cnt"])
    return counts


def get_remaining_print_copies() -> int:
    """Returns total remaining copies across all active queued/printing/paused jobs."""
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT COALESCE(SUM(copies_requested - copies_printed), 0) AS rem
            FROM print_jobs
            WHERE print_status IN ('queued', 'printing', 'paused')
              AND copies_printed < copies_requested
            """
        ).fetchone()
        return int(row["rem"]) if row else 0
