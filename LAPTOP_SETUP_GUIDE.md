# Laptop Setup & Live-Event Operator Guide
### Plaid Holiday Party 12.04.2026 — Party Print Booth

---

## 1. Prerequisites
- **Windows 11** laptop (ASUS Vivobook Pro 15 or similar), **plugged into AC power** (HUD flashes a red `ON BATTERY — CHECK AC` badge if unplugged!)
- **Python 3.10+** installed with **"Add python.exe to PATH"** checked
- **Adobe Lightroom Classic**
- **Canon SELPHY CP1500** connected via USB-C, loaded with Canon **RP-108** 4x6" paper (18 sheets/tray) and ink ribbon (54 prints/cassette)

---

## 2. One-Time Laptop Setup
1. Double-click **`setup_laptop.bat`** to create `%LOCALAPPDATA%\PartyPrintBooth\.venv`, install dependencies, seed `config.json`, and run `list_printers.py`.
2. Edit `config.json`:
   - Fill in your **Zenfolio** `username` and `password` (`gallery_url: https://www.zenfolio.com/telis/e/p143105713`, `gallery_id: 143105713`).
   - Set `"dry_run": false` for real printing (`true` simulates 41s prints offline).

---

## 3. Plaid Overlays (`build_overlays.py`)
Official Plaid Holiday Party overlays (`assets/overlay.png` landscape + `assets/overlay_portrait.png` portrait) are pre-built from `assets/print_assets/`:
- Re-generate anytime from `config.json` (`overlay_branding`):
  ```bat
  %LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe build_overlays.py
  ```
- Pass `--template-guide` to export Photoshop/Canva CP1500 bleed-zone guides.

---

## 4. Critical Windows 11 SELPHY CP1500 Borderless Setup
1. Open **Windows Settings > Bluetooth & devices > Printers & scanners > Canon SELPHY CP1500 > Printing preferences**.
2. Set **Paper Size** to **Postcard (4x6" / 100x148 mm)** and enable **Borderless**.
3. Run `list_printers.py` and confirm **`BORDERLESS OK`**.

---

## 5. Install Lightroom Classic Plugin (3 Export Presets)
1. In Lightroom Classic: **File > Plug-in Manager... > Add** -> select **`PartyPrintBooth.lrplugin`**.
2. Create three Export Presets using **Export To: Party Print Booth**:
   - **Preset 1 — Booth Print + Gallery** (`hud_review`): Sends framed 4x6 to HUD for `1`–`6` print choice.
   - **Preset 2 — Digital Gallery Only** (`digital_only`): Applies Plaid 4x6 frame, 0 prints, queues straight to Zenfolio.
   - **Preset 3 — Roaming / Candid Clean** (`roaming_clean`): Unframed/uncropped original aspect ratio, 0 prints, queues straight to Zenfolio.

---

## 6. Day-of-Event Operation & Shortcuts
1. Double-click **`run_booth.bat`** (auto-restarts on unexpected crash; crash-recovery auto-pauses the print queue safely until you verify the tray and click **Resume Queue**).
2. Put the browser in **Fullscreen (`⛶` / F11)**.
3. **HUD Shortcuts** (suppressed automatically while typing in the Group Label field):
   - **`1`–`6`**: Print `1`–`6` copies of selected keeper (auto-uploads other waiting burst keepers as Digital Only if checked)
   - **`0`**: Digital Only (0 prints)
   - **`A`**: Confirm All waiting keepers as Digital Only
   - **`X` / `Delete`**: Skip / Discard current waiting keeper
   - **`ArrowLeft` / `ArrowRight`**: Cycle waiting burst keepers
   - **`Space`**: Open / close fullscreen **Guest Pose-Picker Lightbox**
   - **`R`**: Open fullscreen **Roaming Standby Screen** (displays guest QR code `/api/gallery-qr.svg` + live print ETA while photographer roams; `Esc` exits)
4. When **RELOAD PAPER TRAY** or **SWAP INK RIBBON** appears, wait for any ejecting card to finish, replace the RP-108 media, and click the 1-click **Reloaded Tray (+18)** / **Swapped Ribbon (+54)** button.
5. If venue Wi-Fi drops, keep shooting and printing—the Zenfolio pill displays **"Saved locally — auto-syncs when online"** and drains the backlog automatically when Wi-Fi returns.
