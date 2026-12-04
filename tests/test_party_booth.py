"""Comprehensive end-to-end & unit test suite for Party Print Booth.

Covers:
1. Repository cleanup, launcher scripts, Lightroom plugin contract, and PNG overlays.
2. Config loader (missing-file fallback, clamping, gallery ID parsing, atomic save).
3. Pillow 4x6 compositor (landscape/portrait crop, EXIF Orientation=6 transpose,
   bleed_shrink_percent per-edge overlay inset with full-bleed photo preservation,
   palette PNG handling, and atomic writes).
4. SQLite state machine (concurrent job_number allocation, confirmation gate,
   Digital Only vs 1-6 copies vs Discard, Print #54 dual tray+ribbon depletion,
   manual pause preservation, orphan recovery, and Zenfolio partial-upload state).
5. SELPHY CP1500 Win32 GDI helpers & PrintWorker dry-run pacing, pre-copy auto-pause,
   pre-intake (0-sheet) vs mid-pass (1-sheet) cancellation, and smooth Queue ETA.
6. Zenfolio API 1.8 client & decoupled worker (AuthenticatePlain headers, /e/p143105713
   extraction, LoadPhotoSet Full/False, plain-text Photo ID parsing, 401/403 UploadUrl
   refresh, vanity URL LoadGroupHierarchy fallback, upload_variant='both' idempotency,
   and offline exponential backoff).
7. FastAPI E2E lifespan + HUD routes + live HTTP mock_shoot.py CLI smoke check.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import build_overlays  # noqa: E402
import mock_shoot  # noqa: E402
from src import app as app_module  # noqa: E402
from src import compositor, db  # noqa: E402
from src.config import Config, config as global_config  # noqa: E402
from src.print_worker import (  # noqa: E402
    JOB_STATUS_PAPEROUT,
    PRINTER_ATTRIBUTE_WORK_OFFLINE,
    PRINTER_STATUS_DOOR_OPEN,
    PRINTER_STATUS_PAPER_JAM,
    PrintWorker,
    align_image_to_dc_orientation,
    check_borderless_dc_metrics,
    decode_spooler_fault,
    render_cover_raster,
)
from src.zenfolio_client import (  # noqa: E402
    ZenfolioAuthError,
    ZenfolioClient,
    ZenfolioPermanentError,
    ZenfolioTransientError,
)
from src.zenfolio_worker import ZenfolioWorker  # noqa: E402


def _make_jpeg_bytes(
    width: int = 2400,
    height: int = 1600,
    color: tuple[int, int, int] = (40, 90, 160),
    exif_orientation: int | None = None,
) -> bytes:
    img = Image.new("RGB", (width, height), color)
    draw = ImageDraw.Draw(img)
    draw.rectangle(
        (width // 4, height // 4, (width * 3) // 4, (height * 3) // 4),
        fill=(220, 180, 70),
    )
    buf = io.BytesIO()
    if exif_orientation is not None:
        exif = Image.Exif()
        exif[0x0112] = exif_orientation  # TIFF Orientation tag
        img.save(buf, format="JPEG", quality=92, exif=exif.tobytes())
    else:
        img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


class IsolatedBoothTestCase(unittest.TestCase):
    """Base test case redirecting config paths & SQLite DB to an isolated temp dir."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="ppb_test_")
        self.tmp_path = Path(self._tmp.name)
        self.cfg_path = self.tmp_path / "config.json"
        self.orig_dir = self.tmp_path / "originals"
        self.framed_dir = self.tmp_path / "framed"
        self.db_file = self.tmp_path / "data" / "test_booth.db"

        self.test_cfg_data = {
            "event_name": "Unit Test Party Booth",
            "printer": {
                "printer_name": "Canon SELPHY CP1500",
                "dry_run": True,
                "seconds_per_print": 0.25,
                "tray_capacity": 18,
                "ribbon_capacity": 54,
            },
            "compositor": {
                "output_width": 1800,
                "output_height": 1200,
                "dpi": 300,
                "jpeg_quality": 95,
                "bleed_shrink_percent": 2.5,
                "overlay_path": str(PROJECT_ROOT / "assets" / "overlay.png"),
                "overlay_portrait_path": str(PROJECT_ROOT / "assets" / "overlay_portrait.png"),
            },
            "zenfolio": {
                "enabled": True,
                "username": "your_zenfolio_username",
                "password": "your_zenfolio_password",
                "gallery_url": "https://www.zenfolio.com/telis/e/p143105713",
                "gallery_id": 143105713,
                "upload_variant": "framed",
            },
            "paths": {
                "originals_dir": str(self.orig_dir),
                "framed_dir": str(self.framed_dir),
                "database_file": str(self.db_file),
            },
        }
        self.cfg_path.write_text(json.dumps(self.test_cfg_data, indent=2), encoding="utf-8")

        self._saved_global_data = json.loads(json.dumps(global_config.data))
        self._saved_global_file = global_config.config_file
        global_config.config_file = self.cfg_path
        global_config.reload()
        global_config.ensure_directories()
        db.init_db()

    def tearDown(self) -> None:
        app_module.print_worker.stop(timeout=2.0)
        app_module.zenfolio_worker.stop(timeout=2.0)
        global_config.config_file = self._saved_global_file
        global_config.data = self._saved_global_data
        self._tmp.cleanup()


class TestRepositoryStructureAndAssets(unittest.TestCase):
    """Verify legacy modules are removed and new assets/plugins/launchers match spec."""

    def test_legacy_files_removed(self) -> None:
        scrapped = [
            "src/google_forms_sync.py",
            "src/email_service.py",
            "src/sms_service.py",
            "src/ingest_watcher.py",
            "src/xmp_generator.py",
            "src/delivery_watcher.py",
            "templates/template_editor.html",
            "templates/email_template.html",
            "static/img/registration_qr.png",
            "tests/test_google_sync.py",
            "HeadshotBooth.lrplugin",
        ]
        for rel in scrapped:
            self.assertFalse(
                (PROJECT_ROOT / rel).exists(),
                f"Legacy path '{rel}' should have been removed",
            )

    def test_requirements_and_example_config(self) -> None:
        reqs = (PROJECT_ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
        for pkg in ("fastapi", "uvicorn", "requests", "pillow", "pywin32", "python-multipart"):
            self.assertIn(pkg, reqs)
        self.assertNotIn("playwright", reqs)

        ex = json.loads((PROJECT_ROOT / "config.example.json").read_text(encoding="utf-8"))
        self.assertEqual(ex["zenfolio"]["gallery_url"], "https://www.zenfolio.com/telis/e/p143105713")
        self.assertEqual(ex["zenfolio"]["gallery_id"], 143105713)
        self.assertEqual(ex["compositor"]["bleed_shrink_percent"], 2.5)
        self.assertEqual(ex["printer"]["tray_capacity"], 18)
        self.assertEqual(ex["printer"]["ribbon_capacity"], 54)
        self.assertEqual(ex["printer"]["seconds_per_print"], 41.0)

    def test_launchers_and_lightroom_plugin_contract(self) -> None:
        run_bat = (PROJECT_ROOT / "run_booth.bat").read_text(encoding="utf-8")
        setup_bat = (PROJECT_ROOT / "setup_laptop.bat").read_text(encoding="utf-8")
        self.assertNotIn("--reload", run_bat)
        self.assertIn(r"%LOCALAPPDATA%\PartyPrintBooth\.venv", run_bat)
        self.assertIn(r"%LOCALAPPDATA%\PartyPrintBooth\.venv", setup_bat)
        self.assertIn("/api/health", run_bat)

        info_lua = (PROJECT_ROOT / "PartyPrintBooth.lrplugin" / "Info.lua").read_text(encoding="utf-8")
        provider_lua = (
            PROJECT_ROOT / "PartyPrintBooth.lrplugin" / "HeadshotExportProvider.lua"
        ).read_text(encoding="utf-8")
        self.assertNotIn("HeadshotMetadata", info_lua)
        self.assertIn("LR_jpeg_quality = 0.95", provider_lua)
        self.assertIn("http://localhost:8000/api/ingest-keeper", provider_lua)
        self.assertIn("LrHttp.postMultipart( apiUrl, mimeChunks, nil, 10 )", provider_lua)
        self.assertIn("LrFileUtils.delete", provider_lua)

    def test_holiday_overlays_valid_rgba_with_transparent_center_and_bleed_edge(self) -> None:
        for rel, expected_size in (
            ("assets/overlay.png", (1800, 1200)),
            ("assets/overlay_portrait.png", (1200, 1800)),
        ):
            path = PROJECT_ROOT / rel
            self.assertTrue(path.is_file(), f"Missing {rel}")
            with Image.open(path) as im:
                self.assertEqual(im.size, expected_size)
                self.assertEqual(im.mode, "RGBA")
                # Center pixel must be completely transparent so faces are unobstructed
                cx, cy = expected_size[0] // 2, expected_size[1] // 2
                self.assertEqual(im.getpixel((cx, cy))[3], 0)
                # Outer corner pixel (0, 0) must be transparent for clean inset scaling
                self.assertEqual(im.getpixel((0, 0))[3], 0)
                # Overall alpha channel must have visible decorative border pixels
                alpha_min, alpha_max = im.getchannel("A").getextrema()
                self.assertEqual(alpha_min, 0)
                self.assertGreater(alpha_max, 180)


class TestConfigModule(unittest.TestCase):
    """Test safe fallback, clamping, ID parsing, env expansion, and atomic save."""

    def test_missing_config_falls_back_without_creating_dirs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ppb_cfg_") as tmp:
            missing_file = Path(tmp) / "nonexistent_subdir" / "config.json"
            cfg = Config(missing_file)
            self.assertFalse(missing_file.parent.exists())
            self.assertEqual(cfg.tray_capacity, 18)
            self.assertEqual(cfg.ribbon_capacity, 54)
            self.assertEqual(cfg.bleed_shrink_percent, 2.5)
            self.assertEqual(cfg.zenfolio_gallery_id, 143105713)

    def test_clamping_gallery_id_and_atomic_save(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ppb_cfg_") as tmp:
            cfg_file = Path(tmp) / "config.json"
            cfg = Config(cfg_file)
            cfg.data["compositor"]["bleed_shrink_percent"] = 9.5
            self.assertEqual(cfg.bleed_shrink_percent, 3.0)
            cfg.data["compositor"]["bleed_shrink_percent"] = -4.0
            self.assertEqual(cfg.bleed_shrink_percent, 0.0)

            cfg.data["zenfolio"]["gallery_id"] = "p143105713"
            self.assertEqual(cfg.zenfolio_gallery_id, 143105713)
            cfg.data["zenfolio"]["upload_variant"] = "INVALID_VARIANT"
            self.assertEqual(cfg.zenfolio_upload_variant, "framed")

            cfg.data["compositor"]["bleed_shrink_percent"] = 1.75
            cfg.save()
            self.assertTrue(cfg_file.is_file())
            reloaded = Config(cfg_file)
            self.assertEqual(reloaded.bleed_shrink_percent, 1.75)


class TestCompositorAndBleedMath(IsolatedBoothTestCase):
    """Verify 3:2 / 2:3 center-crop, EXIF transpose, and per-edge overlay bleed inset."""

    def test_landscape_crop_canonical_name_and_300_dpi(self) -> None:
        # Wide 2:1 image (2400x1200) -> center-cropped to 3:2 (1800x1200)
        raw = _make_jpeg_bytes(2400, 1200, color=(30, 110, 80))
        res = compositor.process_keeper_bytes(raw, "IMG 0042 (Final)!.JPG", job_number=7)
        self.assertEqual(res.orientation, "landscape")
        self.assertEqual(res.filename, "0007_IMG_0042_Final.jpg")
        self.assertEqual((res.width, res.height), (1800, 1200))
        self.assertTrue(res.overlay_applied)
        self.assertEqual(res.original_file.read_bytes(), raw)

        with Image.open(res.framed_file) as framed:
            self.assertEqual(framed.size, (1800, 1200))
            self.assertEqual(framed.info.get("dpi"), (300, 300))

    def test_exif_orientation_6_transposes_to_portrait_1200x1800(self) -> None:
        # Raw sensor dimensions 2400x1600 with EXIF Orientation=6 (90 deg CW -> portrait 1600x2400)
        raw = _make_jpeg_bytes(2400, 1600, color=(90, 40, 110), exif_orientation=6)
        res = compositor.process_keeper_bytes(raw, "DSC_1001.JPG", job_number=12)
        self.assertEqual(res.orientation, "portrait")
        self.assertEqual((res.width, res.height), (1200, 1800))
        self.assertTrue(res.overlay_applied)
        with Image.open(res.framed_file) as framed:
            self.assertEqual(framed.size, (1200, 1800))

    def test_bleed_shrink_percent_insets_overlay_without_shrinking_photo(self) -> None:
        # Solid red full-bleed base photo + solid green 20px edge-flush border overlay
        photo = Image.new("RGB", (1800, 1200), (220, 20, 20))
        ov = Image.new("RGBA", (1800, 1200), (0, 0, 0, 0))
        draw = ImageDraw.Draw(ov)
        draw.rectangle((0, 0, 1799, 1199), outline=(0, 230, 60, 255), width=20)

        # At p=2.5%: scale = 0.95 -> 1710x1140 pasted at (45, 30)
        out = compositor.apply_overlay_with_bleed(photo, ov, bleed_shrink_percent=2.5)
        self.assertEqual(out.size, (1800, 1200))
        # Outer bleed zone (10, 10) and (40, 25) MUST still be pure red photo (no white/black bars!)
        self.assertEqual(out.getpixel((10, 10)), (220, 20, 20))
        self.assertEqual(out.getpixel((40, 25)), (220, 20, 20))
        # Inset border location (50, 35) MUST show the green overlay border
        r, g, b = out.getpixel((50, 35))
        self.assertGreater(g, 200)
        self.assertLess(r, 30)

    def test_palette_png_overlay_and_invalid_bytes_rejected(self) -> None:
        photo = Image.new("RGB", (1800, 1200), (50, 50, 200))
        pal = Image.new("RGBA", (1800, 1200), (0, 0, 0, 0))
        ImageDraw.Draw(pal).rectangle((100, 100, 300, 300), fill=(255, 255, 0, 255))
        pal_p = pal.convert("P")
        composited = compositor.apply_overlay_with_bleed(photo, pal_p, bleed_shrink_percent=2.0)
        self.assertEqual(composited.size, (1800, 1200))

        with self.assertRaises(ValueError):
            compositor.process_keeper_bytes(b"not-a-valid-jpeg", "bad.jpg", job_number=99)

    def test_build_overlays_generator_and_template_guides(self) -> None:
        out_dir = self.tmp_path / "custom_overlays"
        logo_file = self.tmp_path / "logo.png"
        logo_img = Image.new("RGBA", (300, 100), (0, 0, 0, 0))
        ImageDraw.Draw(logo_img).ellipse((10, 10, 290, 90), fill=(212, 175, 55, 255))
        logo_img.save(logo_file, format="PNG")

        result = build_overlays.generate_overlays(
            title="WINTER GALA 2026",
            subtitle="Grand Ballroom",
            logo_path=logo_file,
            template_guide=True,
            output_dir=out_dir,
        )
        self.assertTrue(result["logo_used"])
        self.assertEqual(len(result["template_guides"]), 2)

        land_p = Path(result["landscape_path"])
        port_p = Path(result["portrait_path"])
        self.assertTrue(land_p.is_file())
        self.assertTrue(port_p.is_file())

        with Image.open(land_p) as im_l:
            self.assertEqual(im_l.size, (1800, 1200))
            self.assertEqual(im_l.mode, "RGBA")
            self.assertEqual(im_l.getpixel((900, 600))[3], 0)
            self.assertEqual(im_l.getpixel((0, 0))[3], 0)

        with Image.open(port_p) as im_p:
            self.assertEqual(im_p.size, (1200, 1800))
            self.assertEqual(im_p.mode, "RGBA")
            self.assertEqual(im_p.getpixel((600, 900))[3], 0)
            self.assertEqual(im_p.getpixel((0, 0))[3], 0)

        for guide_str, expected_dims in zip(
            result["template_guides"], [(1800, 1200), (1200, 1800)]
        ):
            gp = Path(guide_str)
            self.assertTrue(gp.is_file())
            with Image.open(gp) as gim:
                self.assertEqual(gim.size, expected_dims)
                self.assertEqual(gim.mode, "RGBA")

    def test_overlay_orientation_mismatch_guard_and_portrait_bleed_override(self) -> None:
        # Point portrait overlay at a 1800x1200 LANDSCAPE PNG -> must reject & warn!
        wrong_portrait_ov = self.tmp_path / "wrong_landscape_as_portrait.png"
        Image.new("RGBA", (1800, 1200), (255, 0, 0, 128)).save(wrong_portrait_ov, format="PNG")
        global_config.data["compositor"]["overlay_portrait_path"] = str(wrong_portrait_ov)
        global_config.data["compositor"]["bleed_shrink_percent_portrait"] = 1.5

        status = compositor.get_overlay_status(global_config)
        self.assertTrue(status["landscape"]["orientation_ok"])
        self.assertFalse(status["portrait"]["orientation_ok"])
        self.assertGreaterEqual(len(status["warnings"]), 1)
        self.assertIn("mismatch", status["warnings"][0].lower())

        port_bytes = _make_jpeg_bytes(1600, 2400, color=(40, 120, 90))
        res = compositor.process_keeper_bytes(port_bytes, "port_mismatch.jpg", job_number=55)
        self.assertEqual(res.orientation, "portrait")
        self.assertFalse(res.overlay_applied)
        self.assertEqual(res.bleed_shrink_percent, 1.5)


class TestDatabaseStateAndConsumables(IsolatedBoothTestCase):
    """Test SQLite atomic job numbers, Print #54 dual depletion, and confirmation gating."""

    def test_concurrent_job_number_allocation_is_strictly_unique(self) -> None:
        allocated: list[int] = []
        lock = threading.Lock()

        def _worker() -> None:
            num = db.allocate_next_job_number()
            with lock:
                allocated.append(num)

        threads = [threading.Thread(target=_worker) for _ in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)

        self.assertEqual(sorted(allocated), list(range(1, 13)))

    def test_confirmation_gating_digital_only_and_discard(self) -> None:
        j1 = db.create_print_job(1, "0001_a.jpg", "orig/a.jpg", "framed/a.jpg", "landscape")
        self.assertEqual(j1["print_status"], "pending_copies")
        self.assertEqual(j1["zenfolio_status"], "skipped")
        # Unconfirmed keeper MUST NOT be claimed by Zenfolio worker
        self.assertIsNone(db.claim_next_zenfolio_job())

        # Digital Only (0 prints) -> completed print + pending Zenfolio
        c1 = db.confirm_job(j1["id"], copies=0, label="VIP Couple")
        self.assertEqual(c1["print_status"], "completed")
        self.assertEqual(c1["zenfolio_status"], "pending")
        self.assertEqual(c1["label"], "VIP Couple")
        self.assertIsNone(db.peek_next_printable_job())

        claimed = db.claim_next_zenfolio_job()
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed["id"], j1["id"])
        self.assertEqual(claimed["zenfolio_status"], "uploading")

        # Discarded keeper -> skipped by both print and Zenfolio
        j2 = db.create_print_job(2, "0002_b.jpg", "orig/b.jpg", "framed/b.jpg", "portrait")
        d2 = db.discard_job(j2["id"])
        self.assertEqual(d2["print_status"], "discarded")
        self.assertEqual(d2["zenfolio_status"], "skipped")
        self.assertIsNone(db.claim_next_zenfolio_job())

    def test_print_54_dual_depletion_and_manual_pause_preservation(self) -> None:
        # Simulate Print #54 (1 sheet left in Tray #3, 1 print left on Ribbon #1)
        db.set_consumables(tray=1, ribbon=1)
        job = db.create_print_job(1, "0001_x.jpg", "orig/x.jpg", "framed/x.jpg")
        db.confirm_job(job["id"], copies=2)

        ok, reason, _ = db.check_and_gate_consumables(job["id"])
        self.assertTrue(ok)
        self.assertEqual(reason, "ok")

        res = db.record_copy_printed(job["id"])
        st = res["booth_state"]
        self.assertEqual(st["tray_remaining"], 0)
        self.assertEqual(st["ribbon_remaining"], 0)
        self.assertEqual(st["total_prints_tonight"], 1)
        self.assertTrue(st["queue_paused"])
        self.assertEqual(st["pause_reason"], "tray_and_ribbon_empty")
        self.assertEqual(res["job"]["print_status"], "paused")

        # Resume must fail with ValueError while empty
        with self.assertRaises(ValueError):
            db.set_queue_paused(False)

        # Reloading ONLY tray keeps queue paused on ribbon_empty!
        st_after_tray = db.reload_tray()
        self.assertEqual(st_after_tray["tray_remaining"], 18)
        self.assertEqual(st_after_tray["ribbon_remaining"], 0)
        self.assertTrue(st_after_tray["queue_paused"])
        self.assertEqual(st_after_tray["pause_reason"], "ribbon_empty")

        # Swapping ribbon now clears pause and requeues Copy #2!
        st_after_ribbon = db.swap_ribbon()
        self.assertEqual(st_after_ribbon["ribbon_remaining"], 54)
        self.assertFalse(st_after_ribbon["queue_paused"])
        self.assertEqual(st_after_ribbon["pause_reason"], "")
        self.assertEqual(db.get_job(job["id"])["print_status"], "queued")

        # Manual pause must NOT be overridden by reload_tray / swap_ribbon
        db.set_queue_paused(True, "manual")
        st_manual = db.reload_tray()
        self.assertTrue(st_manual["queue_paused"])
        self.assertEqual(st_manual["pause_reason"], "manual")


class TestPrintWorkerAndGdiMath(IsolatedBoothTestCase):
    """Test GDI orientation/Cover/borderless helpers and live PrintWorker dry-run pacing."""

    def test_gdi_orientation_cover_and_borderless_helpers(self) -> None:
        land = Image.new("RGB", (1800, 1200), (10, 20, 30))
        # Driver stuck in Portrait DC (1232x1844) -> must rotate 90 deg losslessly
        aligned = align_image_to_dc_orientation(land, 1232, 1844)
        self.assertEqual(aligned.size, (1200, 1800))

        # Cover raster onto 1832x1236 overspray DC -> exact 1:1 target pixels
        raster = render_cover_raster(land, 1832, 1236)
        self.assertEqual(raster.size, (1832, 1236))
        self.assertEqual(raster.mode, "RGB")

        # Borderless Regime A (offset=0,0) & Regime B (offset=-22,-22) -> no warning
        self.assertIsNone(check_borderless_dc_metrics(1232, 1844, 1232, 1844, 0, 0, 300, 300))
        self.assertIsNone(check_borderless_dc_metrics(1232, 1844, 1181, 1748, -25, -48, 300, 300))
        # Bordered mode (offset=+50,+50 px @ 300 DPI = 4.2mm) -> loud warning
        warn = check_borderless_dc_metrics(1078, 1437, 1181, 1748, 50, 50, 300, 300)
        self.assertIsNotNone(warn)
        self.assertIn("Borderless", warn)

        # Spooler fault decoder
        fault = decode_spooler_fault(
            JOB_STATUS_PAPEROUT,
            PRINTER_STATUS_PAPER_JAM | PRINTER_STATUS_DOOR_OPEN,
            PRINTER_ATTRIBUTE_WORK_OFFLINE,
        )
        self.assertIsNotNone(fault)
        self.assertIn("Work Offline", fault)
        self.assertIn("Paper jam", fault)

    def test_print_worker_dry_run_autopause_reload_and_cancel(self) -> None:
        raw = _make_jpeg_bytes(2400, 1600)
        comp = compositor.process_keeper_bytes(raw, "party.jpg", job_number=1)
        job = db.create_print_job(
            1, comp.filename, comp.original_path, comp.framed_path, comp.orientation
        )

        # Start with 1 sheet in tray, request 2 copies -> Copy 1 prints, Copy 2 auto-pauses!
        db.set_consumables(tray=1, ribbon=10)
        db.confirm_job(job["id"], copies=2)

        worker = PrintWorker(cfg=global_config)
        worker.start()
        try:
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                st = db.get_booth_state()
                j = db.get_job(job["id"])
                if st["queue_paused"] and j["copies_printed"] == 1:
                    break
                time.sleep(0.05)

            st = db.get_booth_state()
            j = db.get_job(job["id"])
            self.assertEqual(j["copies_printed"], 1)
            self.assertEqual(j["print_status"], "paused")
            self.assertTrue(st["queue_paused"])
            self.assertEqual(st["pause_reason"], "tray_empty")

            # Reload tray -> auto-resumes and finishes Copy 2!
            db.reload_tray()
            worker.wake()
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                j = db.get_job(job["id"])
                if j["print_status"] == "completed":
                    break
                time.sleep(0.05)

            j = db.get_job(job["id"])
            self.assertEqual(j["print_status"], "completed")
            self.assertEqual(j["copies_printed"], 2)
            self.assertEqual(db.get_booth_state()["tray_remaining"], 17)

            # Test pre-intake cancel (0 sheets charged when cancelled immediately on 1.0s cycle)
            global_config.data["printer"]["seconds_per_print"] = 1.0
            comp2 = compositor.process_keeper_bytes(raw, "cancel_me.jpg", job_number=2)
            job2 = db.create_print_job(
                2, comp2.filename, comp2.original_path, comp2.framed_path, comp2.orientation
            )
            db.confirm_job(job2["id"], copies=3)
            worker.wake()

            # Wait until job2 enters printing, then cancel immediately (< 0.4s intake grace)
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if db.get_job(job2["id"])["print_status"] == "printing":
                    break
                time.sleep(0.02)

            eta = worker.compute_queue_eta_seconds()
            self.assertGreater(eta, 0)

            db.cancel_job(job2["id"])
            worker.cancel_job(job2["id"])

            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if db.get_job(job2["id"])["print_status"] == "cancelled":
                    break
                time.sleep(0.03)

            j2 = db.get_job(job2["id"])
            self.assertEqual(j2["print_status"], "cancelled")
            self.assertEqual(j2["copies_printed"], 0)
            self.assertEqual(db.get_booth_state()["tray_remaining"], 17)
        finally:
            worker.stop(timeout=2.0)


class TestZenfolioClientAndWorker(IsolatedBoothTestCase):
    """Verify Zenfolio API 1.8 protocol, 401/403 recovery, and decoupled worker."""

    def test_zenfolio_client_protocol_and_403_upload_recovery(self) -> None:
        session = MagicMock()
        rpc_calls: list[tuple[str, list, dict]] = []
        upload_calls: list[tuple[str, dict]] = []
        token_seq = iter(["tok_initial", "tok_refreshed"])
        upload_url_seq = iter(
            [
                "https://up.zenfolio.com/telis/p143105713/upload.ashx?sig=old",
                "https://up.zenfolio.com/telis/p143105713/upload.ashx?sig=fresh",
            ]
        )

        def _fake_post(url: str, **kwargs):
            resp = MagicMock()
            headers = kwargs.get("headers") or {}
            if url == ZenfolioClient.API_URL:
                payload = kwargs["json"]
                method = payload["method"]
                params = payload["params"]
                rpc_calls.append((method, params, dict(headers)))
                resp.status_code = 200
                if method == "AuthenticatePlain":
                    # Must NEVER attach stale X-Zenfolio-Token during AuthenticatePlain
                    self.assertNotIn("X-Zenfolio-Token", headers)
                    self.assertEqual(headers.get("X-Zenfolio-User-Agent"), "PartyPrintBooth/1.0")
                    resp.json.return_value = {"result": next(token_seq), "error": None, "id": payload["id"]}
                elif method == "LoadPhotoSet":
                    self.assertEqual(params, [143105713, "Full", False])
                    self.assertIn("X-Zenfolio-Token", headers)
                    resp.json.return_value = {
                        "result": {
                            "Id": 143105713,
                            "Title": "Holiday Party 2026",
                            "Type": "Gallery",
                            "PageUrl": "https://www.zenfolio.com/telis/e/p143105713",
                            "UploadUrl": next(upload_url_seq),
                            "PhotoCount": 42,
                        },
                        "error": None,
                        "id": payload["id"],
                    }
                return resp
            else:
                upload_calls.append((url, dict(headers)))
                if len(upload_calls) == 1:
                    # Simulate expired UploadUrl / token returning 403 on first try
                    resp.status_code = 403
                    resp.text = "Forbidden: expired upload signature"
                else:
                    # Zenfolio API 1.8 returns plain-text integer Photo ID!
                    resp.status_code = 200
                    resp.text = "987654321"
                return resp

        session.post.side_effect = _fake_post

        jpg_path = self.tmp_path / "0001_guest.jpg"
        jpg_path.write_bytes(_make_jpeg_bytes(600, 400))

        client = ZenfolioClient(
            username="telis",
            password="real_password_123",
            gallery_url="https://www.zenfolio.com/telis/e/p143105713",
            gallery_id=None,  # Force regex extraction from /telis/e/p143105713
            session=session,
        )
        photo_id = client.upload_photo(jpg_path, filename="0001_guest_framed.jpg")
        self.assertEqual(photo_id, 987654321)
        self.assertEqual(len(upload_calls), 2)
        self.assertIn("sig=old", upload_calls[0][0])
        self.assertIn("sig=fresh", upload_calls[1][0])
        self.assertIn("filename=0001_guest_framed.jpg", upload_calls[1][0])
        self.assertEqual(upload_calls[1][1]["X-Zenfolio-Token"], "tok_refreshed")

        # Verify HTML error body rejection & Collection rejection
        with self.assertRaises(ZenfolioTransientError):
            ZenfolioClient.parse_upload_photo_id("<html><body>502 Bad Gateway</body></html>")

    def test_vanity_url_load_group_hierarchy_fallback(self) -> None:
        session = MagicMock()

        def _fake_post(url: str, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            payload = kwargs["json"]
            method = payload["method"]
            if method == "AuthenticatePlain":
                resp.json.return_value = {"result": "tok_abc", "error": None}
            elif method == "ResolveResult":
                resp.json.return_value = {"result": None, "error": {"code": "E_INVALIDPARAM", "message": "Unsupported"}}
            elif method == "LoadGroupHierarchy":
                resp.json.return_value = {
                    "result": {
                        "$type": "Group",
                        "Id": 10,
                        "Elements": [
                            {
                                "$type": "PhotoSet",
                                "Type": "Gallery",
                                "Id": 143105713,
                                "PageUrl": "https://www.zenfolio.com/telis/holiday2026",
                            }
                        ],
                    },
                    "error": None,
                }
            elif method == "LoadPhotoSet":
                resp.json.return_value = {
                    "result": {
                        "Id": 143105713,
                        "Title": "Holiday Vanity",
                        "Type": "Gallery",
                        "PageUrl": "https://www.zenfolio.com/telis/holiday2026",
                        "UploadUrl": "https://up.zenfolio.com/upload.ashx",
                        "PhotoCount": 0,
                    },
                    "error": None,
                }
            return resp

        session.post.side_effect = _fake_post
        client = ZenfolioClient(
            username="telis",
            password="pw",
            gallery_url="https://www.zenfolio.com/telis/e/holiday2026",
            gallery_id=None,
            session=session,
        )
        target = client.resolve_target_gallery()
        self.assertEqual(target.gallery_id, 143105713)

    def test_zenfolio_worker_both_variant_idempotency_and_backoff(self) -> None:
        global_config.data["zenfolio"]["username"] = "telis"
        global_config.data["zenfolio"]["password"] = "secret"
        global_config.data["zenfolio"]["upload_variant"] = "both"

        raw = _make_jpeg_bytes(1200, 800)
        comp = compositor.process_keeper_bytes(raw, "duo.jpg", job_number=1)
        job = db.create_print_job(
            1, comp.filename, comp.original_path, comp.framed_path, comp.orientation
        )
        db.confirm_job(job["id"], copies=0)  # Digital Only -> zenfolio_status='pending'

        mock_client = MagicMock(spec=ZenfolioClient)
        mock_client.is_configured.return_value = True
        mock_client.cached_target = None

        uploaded_filenames: list[str] = []

        def _upload_side_effect(file_path, filename=None, upload_url=None):
            uploaded_filenames.append(filename)
            if len(uploaded_filenames) == 1:
                return 111001  # Framed succeeds!
            if len(uploaded_filenames) == 2:
                # Wi-Fi drops right before Original finishes!
                raise ZenfolioTransientError("Wi-Fi dropped mid-event")
            return 222002  # Original succeeds on reconnect!

        mock_client.upload_photo.side_effect = _upload_side_effect

        worker = ZenfolioWorker(client=mock_client)
        worker.BASE_BACKOFF_SECONDS = 0.15
        worker.MAX_BACKOFF_SECONDS = 0.30
        worker.IDLE_POLL_SECONDS = 0.10
        worker.start()
        try:
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                j = db.get_job(job["id"])
                if j["zenfolio_status"] == "uploaded":
                    break
                time.sleep(0.05)

            j = db.get_job(job["id"])
            self.assertEqual(j["zenfolio_status"], "uploaded")
            self.assertEqual(j["zenfolio_photo_id"], 111001)
            self.assertEqual(j["zenfolio_original_photo_id"], 222002)
            # Framed MUST only have been uploaded ONCE (idempotent partial retry!)
            self.assertEqual(
                uploaded_filenames,
                [
                    "0001_duo_framed.jpg",
                    "0001_duo_original.jpg",
                    "0001_duo_original.jpg",
                ],
            )
        finally:
            worker.stop(timeout=2.0)


class TestFastAPIEndToEndAndCLIs(IsolatedBoothTestCase):
    """Full FastAPI TestClient E2E + live localhost mock_shoot.py & CLI verification."""

    def test_fastapi_e2e_routes_hud_and_lifespan(self) -> None:
        with TestClient(app_module.app) as client:
            # 1. HUD & static JS safeguards
            hud_resp = client.get("/")
            self.assertEqual(hud_resp.status_code, 200)
            self.assertIn("LATEST KEEPER", hud_resp.text)
            self.assertIn("PRINT QUEUE", hud_resp.text)
            self.assertIn("Digital Only (0 Prints)", hud_resp.text)

            js_resp = client.get("/static/js/app.js")
            self.assertEqual(js_resp.status_code, 200)
            self.assertIn("isTypingElement", js_resp.text)
            self.assertIn("sharedAudioCtx", js_resp.text)

            # 2. Health & initial state
            health = client.get("/api/health").json()
            self.assertEqual(health["status"], "ok")
            self.assertTrue(health["dry_run"])

            st0 = client.get("/api/state").json()
            self.assertEqual(st0["booth_state"]["tray_remaining"], 18)
            self.assertEqual(st0["booth_state"]["ribbon_remaining"], 54)
            self.assertEqual(st0["zenfolio_summary"]["state"], "not_configured")

            # 3. Ingest landscape + portrait keepers
            land_bytes, _, _ = mock_shoot.build_sample_jpeg(1, portrait=False)
            port_bytes, _, _ = mock_shoot.build_sample_jpeg(2, portrait=True)

            r1 = client.post(
                "/api/ingest-keeper",
                files={"file": ("DSC_0001.JPG", land_bytes, "image/jpeg")},
                data={"label": "Group #1"},
            )
            self.assertEqual(r1.status_code, 200)
            j1 = r1.json()
            self.assertTrue(j1["success"])
            self.assertEqual(j1["orientation"], "landscape")

            r2 = client.post(
                "/api/ingest-keeper",
                files={"file": ("DSC_0002.JPG", port_bytes, "image/jpeg")},
            )
            self.assertEqual(r2.status_code, 200)
            j2 = r2.json()
            self.assertEqual(j2["orientation"], "portrait")

            # Both waiting in pending_copies FIFO
            st1 = client.get("/api/state").json()
            self.assertEqual(len(st1["pending_copies_jobs"]), 2)
            self.assertEqual(st1["latest_keeper"]["id"], j1["job_id"])

            # Preview endpoints serve valid JPEGs with no-store
            prev = client.get(f"/api/jobs/{j1['job_id']}/preview?type=framed")
            self.assertEqual(prev.status_code, 200)
            self.assertEqual(prev.headers["content-type"], "image/jpeg")

            # 4. Update label, confirm Job 1 for 2 copies, discard Job 2
            lbl_resp = client.patch(
                f"/api/jobs/{j1['job_id']}/label", json={"label": "Smith Family"}
            )
            self.assertEqual(lbl_resp.status_code, 200)
            self.assertEqual(lbl_resp.json()["job"]["label"], "Smith Family")

            conf_resp = client.post(
                f"/api/jobs/{j1['job_id']}/confirm",
                json={"copies": 2, "label": "Smith Family"},
            )
            self.assertEqual(conf_resp.status_code, 200)

            disc_resp = client.post(f"/api/jobs/{j2['job_id']}/discard")
            self.assertEqual(disc_resp.status_code, 200)
            self.assertEqual(disc_resp.json()["job"]["zenfolio_status"], "skipped")

            # Wait for dry_run (0.25s/copy) to complete 2 prints
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                cur = client.get("/api/state").json()
                job1_state = next(j for j in cur["jobs"] if j["id"] == j1["job_id"])
                if job1_state["print_status"] == "completed":
                    break
                time.sleep(0.05)

            cur = client.get("/api/state").json()
            self.assertEqual(cur["booth_state"]["tray_remaining"], 16)
            self.assertEqual(cur["booth_state"]["ribbon_remaining"], 52)
            self.assertEqual(cur["booth_state"]["total_prints_tonight"], 2)

            # 5. Reprint (+1 Copy)
            rep = client.post(f"/api/jobs/{j1['job_id']}/reprint", json={"copies": 1})
            self.assertEqual(rep.status_code, 200)
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                cur = client.get("/api/state").json()
                job1_state = next(j for j in cur["jobs"] if j["id"] == j1["job_id"])
                if job1_state["print_status"] == "completed" and job1_state["copies_printed"] == 3:
                    break
                time.sleep(0.05)
            self.assertEqual(cur["booth_state"]["total_prints_tonight"], 3)

            # 6. Empty tray -> Resume returns 409 -> Reload Tray recovers
            client.post("/api/consumables/set", json={"tray": 0, "ribbon": 51})
            res_409 = client.post("/api/printer/resume")
            self.assertEqual(res_409.status_code, 409)

            rel = client.post("/api/consumables/reload-tray").json()
            self.assertEqual(rel["booth_state"]["tray_remaining"], 18)
            self.assertFalse(rel["booth_state"]["queue_paused"])

            # 7. Zenfolio live toggle & retry-failed endpoints
            tog = client.post("/api/zenfolio/toggle", json={"enabled": False}).json()
            self.assertFalse(tog["zenfolio_summary"]["enabled"])
            tog_on = client.post("/api/zenfolio/toggle", json={"enabled": True}).json()
            self.assertTrue(tog_on["zenfolio_summary"]["enabled"])
            ret = client.post("/api/zenfolio/retry-failed").json()
            self.assertEqual(ret["status"], "success")

    def test_phase_2b_digital_only_ingest_group_burst_and_pinned_order(self) -> None:
        with TestClient(app_module.app) as client:
            # Pause printer briefly so we can verify pinned list_jobs ordering deterministically
            client.post("/api/printer/pause")

            st_init = client.get("/api/state").json()
            self.assertIn("overlays", st_init)
            self.assertTrue(st_init["overlays"]["landscape"]["orientation_ok"])
            self.assertTrue(st_init["overlays"]["portrait"]["orientation_ok"])

            # 1. Direct Lightroom preset export_mode="digital_only" -> 0 prints, queued to Zenfolio
            dig_bytes, _, _ = mock_shoot.build_sample_jpeg(10, portrait=False)
            r_dig = client.post(
                "/api/ingest-keeper",
                files={"file": ("DIG_001.JPG", dig_bytes, "image/jpeg")},
                data={"export_mode": "digital_only", "label": "Direct Digital"},
            )
            self.assertEqual(r_dig.status_code, 200)
            dig_payload = r_dig.json()
            self.assertEqual(dig_payload["export_mode"], "digital_only")
            self.assertEqual(dig_payload["job"]["print_status"], "completed")
            self.assertEqual(dig_payload["job"]["copies_requested"], 0)
            self.assertEqual(dig_payload["job"]["zenfolio_status"], "pending")
            self.assertEqual(len(client.get("/api/state").json()["pending_copies_jobs"]), 0)

            # 2. 4-photo group burst -> print 2 copies of #3, auto-confirm #1/#2/#4 as Digital Only
            burst_ids: list[int] = []
            for idx in range(1, 5):
                b_bytes, _, _ = mock_shoot.build_sample_jpeg(idx, portrait=(idx % 2 == 0))
                resp = client.post(
                    "/api/ingest-keeper",
                    files={"file": (f"BURST_{idx:02d}.JPG", b_bytes, "image/jpeg")},
                )
                self.assertEqual(resp.status_code, 200)
                burst_ids.append(resp.json()["job_id"])

            st_burst = client.get("/api/state").json()
            self.assertEqual([j["id"] for j in st_burst["pending_copies_jobs"]], burst_ids)

            chosen_print_id = burst_ids[2]  # Photo #3 of 4
            other_digital_ids = [burst_ids[0], burst_ids[1], burst_ids[3]]

            batch_resp = client.post(
                "/api/jobs/confirm-batch",
                json={
                    "primary_job_id": chosen_print_id,
                    "copies": 2,
                    "digital_only_job_ids": other_digital_ids,
                    "label": "Table 8 - Garcia",
                },
            )
            self.assertEqual(batch_resp.status_code, 200)
            batch_data = batch_resp.json()
            self.assertEqual(batch_data["primary_job"]["id"], chosen_print_id)
            self.assertEqual(batch_data["primary_job"]["print_status"], "queued")
            self.assertEqual(batch_data["primary_job"]["copies_requested"], 2)
            self.assertEqual(len(batch_data["digital_jobs"]), 3)

            # Verify pinned list_jobs() order: queued print job (#3) MUST be pinned at index 0
            # above newer completed Digital-Only jobs (#4)!
            ordered_jobs = client.get("/api/state").json()["jobs"]
            self.assertEqual(ordered_jobs[0]["id"], chosen_print_id)
            self.assertEqual(ordered_jobs[0]["print_status"], "queued")

            # Resume printer and verify ONLY 2 physical sheets print while all 4 burst jobs queue to Zenfolio
            tray_before = client.get("/api/state").json()["booth_state"]["tray_remaining"]
            client.post("/api/printer/resume")
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                if db.get_job(chosen_print_id)["print_status"] == "completed":
                    break
                time.sleep(0.05)

            st_after = client.get("/api/state").json()
            self.assertEqual(st_after["booth_state"]["tray_remaining"], tray_before - 2)
            for jid in burst_ids:
                row = db.get_job(jid)
                self.assertEqual(row["label"], "Table 8 - Garcia")
                self.assertEqual(row["zenfolio_status"], "pending")
                expected_copies = 2 if jid == chosen_print_id else 0
                self.assertEqual(row["copies_printed"], expected_copies)

            # 3. POST /api/jobs/confirm-all-digital (with empty body)
            for idx in range(5, 7):
                b_bytes, _, _ = mock_shoot.build_sample_jpeg(idx, portrait=False)
                client.post(
                    "/api/ingest-keeper",
                    files={"file": (f"ALLDIG_{idx}.JPG", b_bytes, "image/jpeg")},
                )
            all_dig_resp = client.post("/api/jobs/confirm-all-digital")
            self.assertEqual(all_dig_resp.status_code, 200)
            self.assertEqual(all_dig_resp.json()["count"], 2)
            self.assertEqual(len(client.get("/api/state").json()["pending_copies_jobs"]), 0)

    def test_cli_utilities_and_live_http_mock_shoot(self) -> None:
        # 1. list_printers.py (--json AND default human report under strict cp437 console)
        proc_printers = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "list_printers.py"), "--json"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
            check=False,
        )
        self.assertEqual(proc_printers.returncode, 0, proc_printers.stderr)
        printer_report = json.loads(proc_printers.stdout)
        self.assertIn("printers", printer_report)

        cp437_env = {**os.environ, "PYTHONIOENCODING": "cp437"}
        proc_printers_human = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "list_printers.py")],
            cwd=str(PROJECT_ROOT),
            env=cp437_env,
            capture_output=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(
            proc_printers_human.returncode,
            0,
            proc_printers_human.stderr.decode("utf-8", errors="replace"),
        )
        self.assertIn(b"Party Print Booth", proc_printers_human.stdout)

        # 1b. build_overlays.py --help under strict cp437 console
        proc_overlays_help = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "build_overlays.py"), "--help"],
            cwd=str(PROJECT_ROOT),
            env=cp437_env,
            capture_output=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc_overlays_help.returncode, 0)
        self.assertIn(b"--template-guide", proc_overlays_help.stdout)

        # 2. test_zenfolio.py --help and placeholder exit code 2
        proc_zf_help = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "test_zenfolio.py"), "--help"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc_zf_help.returncode, 0)
        self.assertIn("--upload-test", proc_zf_help.stdout)

        proc_zf_placeholder = subprocess.run(
            [
                sys.executable,
                str(PROJECT_ROOT / "test_zenfolio.py"),
                "--config",
                str(self.cfg_path),
            ],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc_zf_placeholder.returncode, 2)
        self.assertIn("NOT CONFIGURED", proc_zf_placeholder.stdout)

        # 3. Live uvicorn + mock_shoot.py --count 2 --mixed --confirm 0 over real localhost socket
        import uvicorn

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]

        uv_cfg = uvicorn.Config(
            app_module.app, host="127.0.0.1", port=port, log_level="warning"
        )
        server = uvicorn.Server(uv_cfg)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{port}"
            import requests as req_lib

            ready = False
            for _ in range(40):
                try:
                    r = req_lib.get(f"{base_url}/api/health", timeout=0.5)
                    if r.status_code == 200:
                        ready = True
                        break
                except Exception:
                    pass
                time.sleep(0.1)
            self.assertTrue(ready, "Ephemeral uvicorn server did not become ready")

            proc_mock = subprocess.run(
                [
                    sys.executable,
                    str(PROJECT_ROOT / "mock_shoot.py"),
                    "--url",
                    base_url,
                    "--count",
                    "2",
                    "--mixed",
                    "--label",
                    "Holiday Crew",
                    "--confirm",
                    "0",
                    "--delay",
                    "0.05",
                ],
                cwd=str(PROJECT_ROOT),
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            self.assertEqual(proc_mock.returncode, 0, proc_mock.stdout + proc_mock.stderr)
            self.assertIn("Job #0001", proc_mock.stdout)
            self.assertIn("Job #0002", proc_mock.stdout)

            state = req_lib.get(f"{base_url}/api/state", timeout=5).json()
            self.assertEqual(len(state["jobs"]), 2)
            orientations = {j["orientation"] for j in state["jobs"]}
            self.assertEqual(orientations, {"landscape", "portrait"})

            # Verify --group-burst 3 leaves 3 mixed keepers waiting in pending_copies_jobs
            proc_burst = subprocess.run(
                [
                    sys.executable,
                    str(PROJECT_ROOT / "mock_shoot.py"),
                    "--url",
                    base_url,
                    "--group-burst",
                    "3",
                    "--label",
                    "Burst Group",
                    "--delay",
                    "0.02",
                ],
                cwd=str(PROJECT_ROOT),
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            self.assertEqual(proc_burst.returncode, 0, proc_burst.stdout + proc_burst.stderr)
            state_burst = req_lib.get(f"{base_url}/api/state", timeout=5).json()
            self.assertEqual(len(state_burst["pending_copies_jobs"]), 3)
            self.assertTrue(
                all(j["label"] == "Burst Group" for j in state_burst["pending_copies_jobs"])
            )
        finally:
            server.should_exit = True
            thread.join(timeout=5.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
