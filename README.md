# Party Print Booth — Plaid Holiday Party 12.04.2026

Streamlined live-event photo print booth for **Canon SELPHY CP1500 (RP-108 4x6")**, **Adobe Lightroom Classic**, and **Zenfolio** single-gallery sync.

> See **[LAPTOP_SETUP_GUIDE.md](LAPTOP_SETUP_GUIDE.md)** for the complete Windows 11, Canon EOS R5 Mark II (`C1`/`C2`), Lightroom Classic tether/export, and Booth <-> Roaming event playbook.

## Booth Export Modes (Lightroom Classic -> HUD)
All same-day uploads pass through `src/compositor.py` with the official **Plaid Holiday Party 12.04.2026** 300 DPI keepsake frame (`assets/overlay.png` landscape `1800x1200` / `assets/overlay_portrait.png` portrait `1200x1800`) so every print and digital gallery photo looks cohesive:
1. **Booth HUD (`hud_review`)**: Sends framed keeper(s) to the **15.6" HUD** (`http://localhost:8000`) — compare bursts with `ArrowLeft` / `ArrowRight` (or `Space` for the Guest Pose-Picker Lightbox), press `1`–`6` to print (auto-uploading sibling waiting keepers as Digital Only), `0` for Digital Only, or `X`/`Delete` to discard.
2. **Digital Gallery Only (`digital_only`)**: Applies the Plaid 4x6 keepsake frame, skips printing (`0` copies), and queues straight to Zenfolio.

## Roaming Standby Screen & Offline QR
- Press **`R`** (or click **🚶 Roaming**) on the HUD when stepping away from the booth to shoot floor candids to memory cards.
- Displays the Plaid-styled Standby Sign with live SELPHY print countdown. The **Guest Gallery QR code** is **hidden by default** so you can curate/approve the gallery before sharing; click **`Show Gallery QR`** on the standby screen (or **`📱 QR`** in the top bar) anytime to display `/api/gallery-qr.svg`.

## Quick Start
1. Run `setup_laptop.bat` (creates `%LOCALAPPDATA%\PartyPrintBooth\.venv`, installs `requirements.txt`, copies `config.example.json` to `config.json`, checks printers).
2. Edit `config.json` with your Zenfolio credentials and `"dry_run": false` for live printing.
3. Run `list_printers.py` to confirm **`BORDERLESS OK`** on Canon SELPHY CP1500.
4. Run `test_zenfolio.py --upload-test` to verify gallery `p143105713`.
5. Double-click `run_booth.bat` (auto-restarts on unexpected exit, keeps Windows display/USB awake, monitors AC power).

## Offline Dry-Run Testing
Set `"dry_run": true` in `config.json`, start `run_booth.bat`, and run:
```bat
%LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe mock_shoot.py --group-burst 4 --label "Table 4"
%LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe mock_shoot.py --count 2 --digital-only
```
