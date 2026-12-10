---
description: Always-on architecture, live-event safety guardrails, and onsite troubleshooting runbook for Party Print Booth.
---

# Party Print Booth — Onsite Agent Runbook

Streamlined print-first booth server (`party-print-booth` branch) running on **Windows 11 + PowerShell 5.1**:
Canon EOS R5 Mark II tethered to **Adobe Lightroom Classic** -> **Canon SELPHY CP1500** (`RP-108` 4"x6" postcard, 18-sheet tray / 54-print ribbon, ~41s/print) + decoupled single-gallery upload to **`https://www.tannerscholten.com/p143105713`** (`gallery_id: 143105713`).

---

## 1. Live-Event Safety Rules (CRITICAL)

1. **NEVER delete, reset, or overwrite** `data/booth.db`, `shoot_folders/originals/`, or `shoot_folders/framed/` during an event — these hold the active print queue, tray/ribbon counters, and un-synced gallery uploads.
2. **NEVER read, print, echo, or stage** `.env` (`ZENFOLIO_USERNAME` / `ZENFOLIO_PASSWORD`) or `config.json` (both gitignored). Read `config.example.json` or `src/config.py` to inspect structure.
3. **Use the local venv outside Google Drive** in PowerShell 5.1 (use `;` between commands, not `&&` or `||`):
   ```powershell
   & "$env:LOCALAPPDATA\PartyPrintBooth\.venv\Scripts\python.exe" <script_or_module>
   ```
   *(Fallback: `py -3` if `setup_laptop.bat` has not created `%LOCALAPPDATA%\PartyPrintBooth\.venv` yet.)*
4. **Hot-Reload vs. Server Restart**:
   - `run_booth.bat` runs `uvicorn src.app:app --host 127.0.0.1 --port 8000` **without `--reload`** so code edits never kill an active SELPHY print mid-sheet.
   - Replacing `assets/overlay.png` or `assets/overlay_portrait.png` takes effect **immediately on the next Lightroom export** (zero restart).
   - Editing `templates/hud.html` or `static/*` takes effect on browser refresh (`Ctrl+F5`).
   - Editing `src/*.py` or `config.json`: wait for printer status to show **Idle**, press `Ctrl+C` in the `run_booth.bat` terminal window, and double-click `run_booth.bat` again (SQLite recovers state safely on startup).

---

## 2. System Architecture & Key Files

- **`PartyPrintBooth.lrplugin/HeadshotExportProvider.lua`**: Lightroom Classic export plugin (`sRGB` JPEG `95%`) posting multipart (`file`, `export_mode`, Lightroom star `rating` `0..5`) to `http://127.0.0.1:8000/api/ingest-keeper`.
- **`src/compositor.py` & `build_overlays.py`**: Center-crops to `3:2` (`1800x1200` landscape) or `2:3` (`1200x1800` portrait) at `300 DPI` (`LANCZOS`), alpha-composites `assets/overlay.png` / `assets/overlay_portrait.png`, validates central RGBA transparency (auto-skips opaque Canva exports with a HUD warning), and saves atomically to `shoot_folders/originals/` and `shoot_folders/framed/`.
- **`src/print_worker.py` & `list_printers.py`**: Single-thread Windows GDI (`win32print`, `win32ui`, `PIL.ImageWin.Dib`) worker pacing 1 copy at a time with cloned per-user `DEVMODE` (`Borderless`/`Postcard`, `Copies=1`), transient USB-C/WinSpool error recovery, and tray (`18`) / ribbon (`54`) auto-pause gates.
- **`src/zenfolio_client.py`, `src/zenfolio_worker.py`, `test_zenfolio.py`**: Decoupled background Zenfolio API 1.8 uploader targeting `https://www.tannerscholten.com/p143105713` (`gallery_id: 143105713`, resolving credentials from env/`.env`/`config.json`). Uploads confirmed booth keepers in gapless chronological order (`Plaid_Holiday_Party_001.jpg`, ...), leaving skipped/discarded shots out of the gallery and retrying offline drops with exponential backoff.
- **`src/app.py`, `src/db.py`, `src/qr_svg.py`, `templates/hud.html`, `static/js/app.js`, `static/css/style.css`**: FastAPI server + SQLite (`BEGIN IMMEDIATE`) + 1s-polled HUD. Shortcuts (disabled while typing in Group Label): `1`–`6` print copies (auto-confirming waiting burst siblings as Digital Only), `0` Digital Only, `A` All Digital, `X`/`Delete` Discard, `ArrowLeft`/`ArrowRight` step filmstrip, `Space` Guest Lightbox, `Q` Guest Gallery QR (`https://www.tannerscholten.com/p143105713`), `R` Roaming Standby Sign.
- **Full Event Playbook & Client Specs**: See `LAPTOP_SETUP_GUIDE.md` and `client_proofs/CLIENT_OVERLAY_SPECS.md`.
- **12.04.2026 Onsite Debrief & Desktop Redesign Priorities**: See `POST_EVENT_DEBRIEF_2026_12_04.md` for live-event telemetry, Windows 11 IPP/SELPHY findings, `96px` client frame notes, and HUD improvement items.

---

## 3. Fast Onsite Troubleshooting Commands

```powershell
# 1. Verify custom client overlays (assets/overlay.png & overlay_portrait.png) without overwriting
& "$env:LOCALAPPDATA\PartyPrintBooth\.venv\Scripts\python.exe" build_overlays.py --verify-custom

# 2. Regenerate built-in Anthropologie x Plaid overlays (if needed)
& "$env:LOCALAPPDATA\PartyPrintBooth\.venv\Scripts\python.exe" build_overlays.py

# 3. Inspect Windows printer name and confirm [BORDERLESS OK]
& "$env:LOCALAPPDATA\PartyPrintBooth\.venv\Scripts\python.exe" list_printers.py

# 4. Test Zenfolio auth & gallery resolution safely (ONLY use --upload-test paired with --cleanup!)
& "$env:LOCALAPPDATA\PartyPrintBooth\.venv\Scripts\python.exe" test_zenfolio.py

# 5. Simulate Lightroom exports into a running local HUD
& "$env:LOCALAPPDATA\PartyPrintBooth\.venv\Scripts\python.exe" mock_shoot.py

# 6. Run full isolated unit test suite (safe anytime; uses temp dirs, never touches data/booth.db)
& "$env:LOCALAPPDATA\PartyPrintBooth\.venv\Scripts\python.exe" -W error::DeprecationWarning -W ignore::DeprecationWarning:fastapi.testclient -m unittest discover -s tests -v
```

### Quick Config Adjustments (`config.json` — Restart Server When Printer Is Idle)
- **SELPHY clips overlay edges**: Increase `compositor.bleed_shrink_percent` from `0.0` toward `1.5`–`3.0` (keep `0.0` for grounded full-bleed footers).
- **Semi-gloss ETA tuning**: If using a slower overcoat pass, raise `printer.seconds_per_print` (e.g. `44.0`).
- **Printer mismatch**: Run `list_printers.py` and match `printer.printer_name` to the exact Windows queue name.
