# Party Print Booth — Plaid Holiday Party 12.04.2026

Streamlined live-event photo print booth for **Canon SELPHY CP1500 (RP-108 4x6")**, **Adobe Lightroom Classic**, and **Zenfolio** single-gallery sync.

> See **[LAPTOP_SETUP_GUIDE.md](LAPTOP_SETUP_GUIDE.md)** for the complete Windows 11, Canon EOS R5 Mark II (`C1`/`C2`), Lightroom Classic Star-Pick + `Ctrl+Alt+Shift+E` tether/export, and client overlay drop-in playbook.

## Booth Export Modes (Lightroom Classic -> HUD)
All same-day uploads pass through `src/compositor.py` with the active 300 DPI keepsake frame (`assets/overlay.png` landscape `1800x1200` / `assets/overlay_portrait.png` portrait `1200x1800`) and upload sequentially to Zenfolio (`Plaid_Holiday_Party_001.jpg`, `_002.jpg`, ...):
1. **Booth HUD (`hud_review`) — Star-Pick + `Ctrl+Alt+Shift+E`**:
   - In Lightroom, tap **`1`** (1 star ★) on the group's favorite pose, select all keepers in the burst, and press **`Ctrl+Alt+Shift+E`** (Export with Previous).
   - On the **15.6" HUD** (`http://localhost:8000`), the ★ pose is automatically pre-selected in **Latest Keeper** (gold `★` badge in the filmstrip). Press **`1`–`6`** to print that pose (sibling keepers auto-queue as Digital Only), **`0`** for Digital Only, **`Space`** for Guest Pose-Picker Lightbox, or **`X`/`Delete`** to discard.
2. **Digital Gallery Only (`digital_only`)**:
   - Applies the 4x6 keepsake frame, skips printing (`0` copies), and queues straight to Zenfolio.

## Roaming Standby Sign & Live Guest Gallery QR
- Press **`R`** (or click **🚶 Roaming**) on the HUD when stepping away from the booth to shoot floor candids to memory cards.
- Displays the Plaid Standby Sign with live SELPHY print countdown and the offline-generated **Guest Gallery QR code** (`/api/gallery-qr.svg` -> `https://www.tannereli.com/plaid26`, **ON by default** with an operator **Hide Gallery QR** toggle).
- Press **`Q`** (or click **📱 QR (Q)**) anytime on the HUD to pop up the Guest Gallery QR modal + Copy URL button.

## Client Custom Overlay Drop-In (10 Seconds)
Client-editable starter templates and specs live in `client_proofs/template_kit/` & `client_proofs/CLIENT_OVERLAY_SPECS.md`:
1. Drop the client's transparent PNGs into `assets/overlay.png` (`1800x1200`) and `assets/overlay_portrait.png` (`1200x1800`).
2. Run `--verify-custom` (checks transparency window, aspect ratio, and generates synthetic proofs without overwriting their PNGs):
   ```bat
   %LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe build_overlays.py --verify-custom
   ```

## Quick Start
1. Run `setup_laptop.bat` (creates `%LOCALAPPDATA%\PartyPrintBooth\.venv`, installs `requirements.txt`, copies `config.example.json` to `config.json`, checks printers).
2. Provide your Zenfolio credentials via `.env` (`ZENFOLIO_USERNAME` / `ZENFOLIO_PASSWORD`, gitignored) or `config.json`, and set `"dry_run": false` for live printing.
3. Run `list_printers.py` to confirm **`[BORDERLESS OK]`** on Canon SELPHY CP1500.
4. Run `test_zenfolio.py --upload-test --cleanup` to verify vanity URL `https://www.tannereli.com/plaid26` (`143105713`) and clean up the test photo automatically.
5. Double-click `run_booth.bat` (auto-restarts on unexpected exit, keeps Windows display/USB awake, monitors AC power).
