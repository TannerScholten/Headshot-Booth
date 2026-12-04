# Event Playbook & Laptop Setup Guide
### Plaid Holiday Party 12.04.2026 — Party Print Booth

---

## 1. Laptop & Windows 11 Setup
1. **Google Drive Offline Pinning**: Right-click the project folder in `G:\My Drive\...` -> **Offline access -> Available offline** so venue Wi-Fi drops never stall file reads.
2. **One-Time Setup (`setup_laptop.bat`)**: Double-click `setup_laptop.bat` to create a fast local venv at `%LOCALAPPDATA%\PartyPrintBooth\.venv` (kept off Google Drive), install `requirements.txt`, and create `config.json`.
3. **AC Power & USB Selective Suspend**:
   - Keep the laptop **plugged into AC power** at all times (the HUD flashes a red **`ON BATTERY — CHECK AC`** warning if unplugged).
   - Open **Control Panel -> Power Options -> Change plan settings -> Change advanced power settings -> USB settings -> USB selective suspend setting** -> set to **Disabled** (on both Battery and Plugged in).
4. **Dedicated USB Ports**: Plug the **Canon EOS R5 Mark II** USB-C tether cable and the **Canon SELPHY CP1500** USB-C cable into **separate physical USB ports** on the laptop (avoid sharing an unpowered hub).
5. **Windows 11 SELPHY CP1500 Borderless Setup (CRITICAL)**:
   - Open **Windows Settings -> Bluetooth & devices -> Printers & scanners -> Canon SELPHY CP1500 -> Printing preferences**.
   - Set **Paper Size** = **Postcard (4x6" / 100x148 mm)** and **Borderless** = **On**. Click **Apply** and **OK**.
6. **Pre-Event Terminal Checks**:
   - Store your Zenfolio credentials safely in `.env` (`ZENFOLIO_USERNAME=...` and `ZENFOLIO_PASSWORD=...` in the repo root or home directory — gitignored!) or in `config.json`.
   - Verify `config.json` has `gallery_url: "https://www.tannereli.com/plaid26"`, `public_gallery_url: "https://www.tannereli.com/plaid26"`, `gallery_id: 143105713`, `upload_filename_prefix: "Plaid_Holiday_Party"`, `bleed_shrink_percent: 0.0`, `upload_variant: "framed"`, and `"dry_run": false`.
   - Verify printer metrics report **`[BORDERLESS OK]`**:
     ```bat
     %LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe list_printers.py
     ```
   - Verify Zenfolio vanity URL `https://www.tannereli.com/plaid26` (`143105713`), authentication, and live upload (with automatic test photo cleanup):
     ```bat
     %LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe test_zenfolio.py --upload-test --cleanup
     ```

---

## 2. Client Custom PNG Overlays — 10-Second Drop-In
Want to send the client Canva/Figma starter files (`client_proofs/template_kit/` + `client_proofs/CLIENT_OVERLAY_SPECS.md`) or swap in their final PNGs?
1. Save the client's transparent PNGs directly over:
   - `assets/overlay.png` (**`1800 x 1200` px**, 300 DPI RGBA, transparent center photo window)
   - `assets/overlay_portrait.png` (**`1200 x 1800` px**, 300 DPI RGBA, transparent center photo window)
2. Run the custom overlay validator (checks orientation, aspect ratio, and transparent center window, and generates preview proofs in `client_proofs/` without touching their files):
   ```bat
   %LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe build_overlays.py --verify-custom
   ```
3. *(To regenerate the built-in Plaid keepsake overlays anytime, run `build_overlays.py`.)*

---

## 3. Canon EOS R5 Mark II Camera Settings (`C1` Booth vs `C2` Roaming)
Configure these shared camera settings first:
- **Choose USB connection app**: **`Photo Import/Remote Control`**
- **Auto power off**: **`Disable`** (prevents tether dropouts between groups)
- **Image Quality**: **`C-RAW`** (much faster USB-C tether transfers than full RAW; avoid `RAW+JPEG` so Lightroom doesn't import duplicate JPEGs)
- **Record func (Dual Cards)**: **`Multiple`** / Backup to both CFexpress + SD

Save two Custom Shooting Modes so switching between Booth and Roaming is **1 click on the mode dial**:
- **`C1` — Booth (Locked Studio Setup)**:
  - **Mode**: Manual (`M`) — **`1/200s`**, **`f/5.6 – f/7.1`** (keeps 2–6 person groups sharp), fixed **`ISO 100–400`**
  - **White Balance**: **Fixed Kelvin** (matched to booth strobe/constant light, e.g. `5200K`–`5600K`)
  - **Shutter Mode**: **Elec. 1st-Curtain** or **Mechanical** *(never Full Electronic shutter with flash/LED banding)*
  - **AF**: Subject detection **People**, Eye Detection **On**
- **`C2` — Floor Roaming (Candids)**:
  - **Exposure / Flash**: Roaming exposure (e.g. `1/160s–1/250s`, `f/2.8–f/4`, **Auto-ISO**, **AWB**, on-camera bounce flash / ETTL)
  - Returning to `C1` guarantees you never accidentally leave Auto-ISO or AWB on when stepping back to the booth!

---

## 4. Lightroom Classic & Tethered Capture Settings
1. **Local SSD Tether Folder (CRITICAL)**:
   - In **File -> Tethered Capture -> Start Tethered Capture...**, set the **Destination** folder on your **local `C:\` SSD** (e.g., `C:\Users\tscho\Pictures\Plaid_Holiday_2026_Tether`) — **NEVER** inside `G:\My Drive`!
2. **Fast Tether Develop Preset**:
   - In the floating Tether Capture Bar, select a lightweight **Develop Settings** preset (basic tone/exposure/color) with **NO AI Subject/Background Masks** (AI masks slow down live culling/exporting).
3. **Install Plugin & Save 2 Export Presets**:
   - In **File -> Plug-in Manager -> Add**, select `PartyPrintBooth.lrplugin`.
   - Create **two** saved Export Presets using **Export To: Party Print Booth** (`JPEG`, **`sRGB`**, Quality **`95`**, **`Resize to Fit` UNCHECKED**):
     - **`1 - Booth HUD (Print + Gallery)`**: Workflow Mode = **`Send to Booth HUD (Choose Print + Framed Upload)`**
     - **`2 - Booth Digital Only (Framed)`**: Workflow Mode = **`Digital Gallery Only (0 Prints - Framed Upload)`**
   - Run **Preset 1** once via `Ctrl+Shift+E` at the start of the night so **`Ctrl+Alt+Shift+E`** (Export with Previous) is locked in for instant 1-keystroke exports all night!

---

## 5. Operating the Booth: Star-Pick + `Ctrl+Alt+Shift+E` & Shortcuts
1. Double-click **`run_booth.bat`** (auto-restarts on unexpected crash; if interrupted mid-print, crash-recovery auto-pauses the queue so you can verify the SELPHY tray before clicking **Resume Queue**).
2. Press **`⛶`** (or `F11`) for fullscreen HUD.
3. **Fastest Group Burst Workflow (Star-Pick + `Ctrl+Alt+Shift+E`)**:
   - As you shoot 2–5 frames of a group, tap **`1`** (1 star ★) in Lightroom on the **winning print pose** (and keep extra keeper poses unstarred or flagged as desired).
   - Select the keepers for that group and press **`Ctrl+Alt+Shift+E`**.
   - The Lightroom plugin sends all selected keepers + their star ratings straight to `127.0.0.1:8000/api/ingest-keeper`.
   - On the HUD, the **★ starred pose is automatically pre-selected** in **Latest Keeper** (gold `★` badge on the filmstrip)! Just press **`1`–`6`** (e.g. `2` for 2 prints) — the ★ pose prints while the other burst keepers automatically queue to Zenfolio as `Plaid_Holiday_Party_001.jpg`, `002.jpg`, ...!
4. **HUD Shortcuts** *(automatically disabled while typing in the Group Label box)*:
   - **`1`–`6`**: Print `1`–`6` copies of the selected keeper (auto-uploads other waiting burst poses as Digital Only when checked)
   - **`0`**: Digital Only (`0` prints, framed upload to Zenfolio)
   - **`A`**: Confirm All waiting poses as Digital Only
   - **`X` / `Delete`**: Skip / Discard current waiting keeper
   - **`ArrowLeft` / `ArrowRight`**: Cycle waiting burst poses
   - **`Space`**: Open / close fullscreen **Guest Pose-Picker Lightbox**
   - **`Q`**: Open / close **Guest Gallery QR Modal** (`https://www.tannereli.com/plaid26`)
   - **`R`**: Open fullscreen **Roaming Standby Sign** (live Guest Gallery QR **ON by default** + SELPHY countdown; `Esc` exits, or click **Hide Gallery QR**)
5. **Media Alerts**: When **RELOAD PAPER TRAY** (`18`) or **SWAP INK RIBBON** (`54`) flashes, wait for any active card to finish ejecting, swap the RP-108 tray/ribbon, and click the 1-click reload/swap button to auto-resume.
6. **Wi-Fi Drops**: Keep shooting and printing—Zenfolio shows **"Saved locally — auto-syncs when online"** and drains the queue automatically when Wi-Fi returns.

---

## 6. Step-by-Step Booth <-> Roaming Flow

### Leaving the Booth to Roam
1. Confirm/print the last booth group on the HUD so nothing is left waiting.
2. Press **`R`** on the HUD to put up the **Roaming Standby Sign** with the live Guest Gallery QR code (`https://www.tannereli.com/plaid26`).
3. Turn the Canon EOS R5 Mark II **OFF**.
4. Unplug the **USB-C tether cable** from the camera.
5. Turn the mode dial from **`C1`** to **`C2`** (Floor Roaming) and turn on-camera bounce flash on.
6. Turn camera **ON** and shoot floor candids directly to memory cards *(do **not** upload roaming candids same-day; deliver them after post-event culling)*.

### Returning to the Booth
1. Turn camera **OFF**.
2. Dial mode back to **`C1`** (Booth Locked) and turn the booth **flash trigger ON**.
3. Plug the **USB-C tether cable** firmly back into the camera.
4. Turn camera **ON**.
5. Confirm **`Canon EOS R5m2`** shows connected in Lightroom Classic's Tether Bar. *(If Lightroom disconnected, go to **File -> Tethered Capture -> Start Tethered Capture** using the exact same session name/folder.)*
6. Press **`Esc`** on the HUD to exit the Standby Sign.
7. Snap **1 quick test frame** to confirm tether + flash sync before calling up the next group!
