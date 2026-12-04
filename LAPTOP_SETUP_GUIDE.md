# Laptop Setup & Live-Event Operator Guide
### Party Print Booth (Canon SELPHY CP1500 + Lightroom Classic + Zenfolio)

---

## 1. Prerequisites
- **Windows 11** laptop (ASUS Vivobook Pro 15 or similar)
- **Python 3.10+** installed with **"Add python.exe to PATH"** checked
- **Adobe Lightroom Classic**
- **Canon SELPHY CP1500** connected via USB-C, loaded with Canon **RP-108** 4x6" postcard paper (18 sheets/tray) and ink ribbon (54 prints/cassette)

---

## 2. One-Time Laptop Setup
1. Open the project folder and double-click **`setup_laptop.bat`**.
   - Creates a fast local virtual environment at `%LOCALAPPDATA%\PartyPrintBooth\.venv` (kept outside Google Drive so multiple machines stay isolated).
   - Installs dependencies (`fastapi`, `uvicorn`, `Pillow`, `pywin32`, `requests`, `jinja2`).
   - Copies `config.example.json` to `config.json` if missing.
   - Runs `list_printers.py` to inspect the Canon SELPHY CP1500.
2. Open `config.json` and fill in your **Zenfolio** `username` and `password` (`gallery_url` and `gallery_id: 143105713` are pre-populated).
   - Set `"dry_run": false` for real printing (`true` simulates 41s prints without touching the printer).

---

## 3. Customizing Print Overlays (Landscape & Portrait)
`assets/overlay.png` (`1800x1200`) and `assets/overlay_portrait.png` (`1200x1800`) use separate layouts so portrait text/logos are never stretched or rotated sideways:
- Edit `"overlay_branding"` in `config.json` (`title`, `subtitle`, `logo_path`, `text_color`, `accent_color`, `bottom_scrim`, `border_frame`) and run:
  ```bat
  %LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe build_overlays.py
  ```
- To design custom frames in Photoshop/Canva, pass `--template-guide` to generate `assets/template_guide_landscape_1800x1200.png` and `assets/template_guide_portrait_1200x1800.png` showing the CP1500 overspray trim zone (red) and safe zone (green).

---

## 4. Critical Windows 11 SELPHY CP1500 Borderless Setup
Windows 11 modern print dialogs ignore per-app borderless settings unless configured in **Printing preferences**:
1. Open **Windows Settings > Bluetooth & devices > Printers & scanners > Canon SELPHY CP1500 > Printing preferences**.
2. Set **Paper Size** to **Postcard (4x6" / 100x148 mm)**.
3. Enable **Borderless** printing.
4. Click **Apply** and **OK**.
5. Re-run `list_printers.py` and confirm it reports **`BORDERLESS OK`** (not `BORDERED MARGINS DETECTED`).

---

## 5. Install the Lightroom Classic Plugin (2 Export Presets)
1. Open **Adobe Lightroom Classic**.
2. Go to **File > Plug-in Manager...** > click **Add**.
3. Select the **`PartyPrintBooth.lrplugin`** folder inside this project.
4. Verify status shows **Installed and running**, then click **Done**.
5. Create two Lightroom Export Presets using **Export To: Party Print Booth**:
   - **Preset 1 — Booth Print + Gallery**: Workflow Mode = **`Send to Booth HUD (Choose Print + Upload)`**.
   - **Preset 2 — Digital Gallery Only**: Workflow Mode = **`Digital Gallery Only (0 Prints — Auto-Upload)`** (for extra poses/candids that need zero prints).

---

## 6. Pre-Event Verification
1. Verify Zenfolio gallery access:
   ```bat
   %LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe test_zenfolio.py
   ```
2. Test full pipeline with `"dry_run": true` in `config.json`:
   - Double-click `run_booth.bat` to open `http://localhost:8000`.
   - Run `mock_shoot.py --group-burst 4 --label "Table 4"` in another terminal, pick 1 pose on the filmstrip, and press `2` to verify 2 prints + 3 auto-queued Digital Only uploads.

---

## 7. Day-of-Event Operation
1. Double-click **`run_booth.bat`** (keeps Windows display & USB-C active via `ES_DISPLAY_REQUIRED`).
2. Put the browser in **Fullscreen (`⛶` / F11)**.
3. Export keepers from Lightroom Classic (`Ctrl+Shift+E`).
4. On the HUD:
   - **Single export**: optionally type a **Group / Guest Label** (hotkeys are suppressed while typing), then press **`1`–`6`**, **Digital Only**, or **Skip / Discard**.
   - **Multi-keeper group burst**: compare thumbnails in the filmstrip (`ArrowLeft` / `ArrowRight` or click), select the **1** pose to print, and press **`1`–`6`**. With **"Also upload other N waiting keeper(s) to Zenfolio"** checked, the remaining keepers automatically upload as Digital Only! Or press **`A`** for **All Digital Only**.
   - Use the **All | Print Queue | Digital Only** pills on the right panel to filter the live job list.
5. When the red banner flashes **RELOAD PAPER TRAY** or **SWAP INK RIBBON**:
   - Wait for any active card to finish ejecting, swap the RP-108 tray/ribbon, and click **Reloaded Tray (+18)** or **Swapped Ribbon (+54)** to auto-resume.
6. If venue Wi-Fi drops, keep shooting and printing normally—Zenfolio uploads pause in backoff and automatically catch up once Wi-Fi returns (or click **↻ Retry** for failed items).
