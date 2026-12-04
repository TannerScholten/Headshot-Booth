# Party Print Booth — Plaid Holiday Party 12.04.2026

Streamlined hybrid photo print & roaming candid booth for **Canon SELPHY CP1500 (RP-108 4x6")**, **Adobe Lightroom Classic**, and **Zenfolio** single-gallery sync.

## Workflow Modes
1. **Booth Print + Upload (`hud_review`)**:
   - Export keeper(s) from Lightroom Classic (`Ctrl+Shift+E`) to `http://localhost:8000/api/ingest-keeper`.
   - `src/compositor.py` saves untouched originals to `shoot_folders/originals/` and Plaid-branded 3:2 (`1800x1200`) / 2:3 (`1200x1800`) @ 300 DPI framed masters to `shoot_folders/framed/`.
   - On the **15.6" HUD**, compare bursts in the filmstrip (`ArrowLeft` / `ArrowRight`, or `Space` for fullscreen Guest Pose-Picker Lightbox), press `1`–`6` to print the chosen pose (sibling keepers auto-upload Digital Only), `0` for Digital Only, or `X`/`Delete` to discard.
2. **Digital Gallery Only (`digital_only`)**:
   - Framed with the Plaid overlay, 0 prints, queued straight to Zenfolio.
3. **Roaming / Candid (`roaming_clean`)**:
   - Skips 3:2 framing/cropping (`skip_framing=True`), keeps native camera aspect ratio (16:9 / 4:5 / 3:2) untouched in `originals/`, and uploads cleanly to Zenfolio (`upload_variant_override="original"`).
   - Press `R` (or click **🚶 Roaming**) on the HUD to display the fullscreen Plaid Standby screen with live SELPHY countdown and an offline-generated Guest Gallery QR code (`/api/gallery-qr.svg`).

## Plaid Brand Overlays (`build_overlays.py`)
`assets/overlay.png` (`1800x1200`) and `assets/overlay_portrait.png` (`1200x1800`) use Plaid's official client assets in `assets/print_assets/` (`Logo-1-BW.png`, `Logo-2-BW.png` trimmed & tinted white, `#00172E`, `#02294B`, `#0B7BBC`, `#2097D0`, `#10D1B7`, `#CCCCFF`):
```bat
%LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe build_overlays.py
```

## Quick Start
1. Run `setup_laptop.bat` (creates `%LOCALAPPDATA%\PartyPrintBooth\.venv`, installs `requirements.txt`, copies `config.example.json` to `config.json`, checks printers).
2. Edit `config.json` with your Zenfolio credentials and `"dry_run": false` for live printing.
3. Run `list_printers.py` to verify `BORDERLESS OK` on Canon SELPHY CP1500.
4. Run `test_zenfolio.py --upload-test` to verify gallery `p143105713`.
5. Double-click `run_booth.bat` (auto-restarts on unexpected exit, keeps Windows display/USB awake, monitors AC power).

## Offline Dry-Run Testing
Set `"dry_run": true` in `config.json`, start `run_booth.bat`, and run:
```bat
%LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe mock_shoot.py --group-burst 4 --label "Table 4"
%LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe mock_shoot.py --count 2 --roaming
```
