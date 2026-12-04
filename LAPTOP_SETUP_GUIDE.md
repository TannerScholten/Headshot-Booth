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
   - Edit `config.json`: enter Zenfolio `username` / `password` and set `"dry_run": false` (`bleed_shrink_percent: 0.0`, `upload_variant: "framed"`).
   - Verify printer metrics report **`[BORDERLESS OK]`**:
     ```bat
     %LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe list_printers.py
     ```
   - Verify Zenfolio gallery `p143105713` authentication & upload:
     ```bat
     %LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe test_zenfolio.py --upload-test
     ```

---

## 2. Canon EOS R5 Mark II Camera Settings (`C1` Booth vs `C2` Roaming)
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

## 3. Lightroom Classic & Tethered Capture Settings
1. **Local SSD Tether Folder (CRITICAL)**:
   - In **File -> Tethered Capture -> Start Tethered Capture...**, set the **Destination** folder on your **local `C:\` SSD** (e.g., `C:\Users\tscho\Pictures\Plaid_Holiday_2026_Tether`) — **NEVER** inside `G:\My Drive`!
2. **Fast Tether Develop Preset**:
   - In the floating Tether Capture Bar, select a lightweight **Develop Settings** preset (basic tone/exposure/color) with **NO AI Subject/Background Masks** (AI masks slow down live culling/exporting).
3. **Install Plugin & Save 2 Export Presets**:
   - In **File -> Plug-in Manager -> Add**, select `PartyPrintBooth.lrplugin`.
   - Create **two** saved Export Presets using **Export To: Party Print Booth** (`JPEG`, **`sRGB`**, Quality **`95`**, **`Resize to Fit` UNCHECKED**):
     - **`1 - Booth HUD (Print + Gallery)`**: Workflow Mode = **`Send to Booth HUD (Choose Print + Framed Upload)`**
     - **`2 - Booth Digital Only (Framed)`**: Workflow Mode = **`Digital Gallery Only (0 Prints - Framed Upload)`**

---

## 4. Operating the Booth & Shortcuts
1. Double-click **`run_booth.bat`** (auto-restarts on unexpected crash; if interrupted mid-print, crash-recovery auto-pauses the queue so you can check the SELPHY tray before clicking **Resume Queue**).
2. Press **`⛶`** (or `F11`) for fullscreen HUD.
3. **HUD Shortcuts** *(automatically disabled while typing in the Group Label box)*:
   - **`1`–`6`**: Print `1`–`6` copies of the selected keeper (auto-uploads other waiting burst poses as Digital Only when checked)
   - **`0`**: Digital Only (`0` prints, framed upload to Zenfolio)
   - **`A`**: Confirm All waiting poses as Digital Only
   - **`X` / `Delete`**: Skip / Discard current waiting keeper
   - **`ArrowLeft` / `ArrowRight`**: Cycle waiting burst poses
   - **`Space`**: Open / close fullscreen **Guest Pose-Picker Lightbox**
   - **`R`**: Open fullscreen **Roaming Standby Sign** (`Esc` exits; QR code stays hidden by default until client approves gallery, or click **Show Gallery QR**)
4. **Media Alerts**: When **RELOAD PAPER TRAY** (`18`) or **SWAP INK RIBBON** (`54`) flashes, wait for any active card to finish ejecting, swap the RP-108 tray/ribbon, and click the 1-click reload/swap button to auto-resume.
5. **Wi-Fi Drops**: Keep shooting and printing—Zenfolio shows **"Saved locally — auto-syncs when online"** and drains the queue automatically when Wi-Fi returns.

---

## 5. Step-by-Step Booth <-> Roaming Flow

### Leaving the Booth to Roam
1. Confirm/print the last booth group on the HUD so nothing is left waiting.
2. Press **`R`** on the HUD to put up the **Roaming Standby Sign** (keeps guests informed; QR remains hidden by default).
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
