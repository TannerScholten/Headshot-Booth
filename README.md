# Party Print Booth

Streamlined live-event photo print booth for **Canon SELPHY CP1500 (RP-108 4x6")**, **Adobe Lightroom Classic**, and **Zenfolio** single-gallery sync.

## Workflow
1. Shoot tethered into Lightroom Classic and cull keepers.
2. Export keeper(s) (`Ctrl+Shift+E`) via **Party Print Booth** (`PartyPrintBooth.lrplugin`) in either mode:
   - **Send to Booth HUD (Choose Print + Upload)** — operator picks print copies (`1`–`6`) or Digital Only (`0`).
   - **Digital Gallery Only (0 Prints — Auto-Upload)** — skips HUD review and queues straight to Zenfolio.
3. `src/compositor.py` saves the untouched original to `shoot_folders/originals/`, center-crops to 3:2 (`1800x1200`) or 2:3 (`1200x1800`) @ 300 DPI, and composites `assets/overlay.png` (horizontal layout) or `assets/overlay_portrait.png` (vertical stacked layout) inside `bleed_shrink_percent` into `shoot_folders/framed/`.
4. On the **15.6" Operator HUD** (`http://localhost:8000`):
   - **Single keeper**: press `1`–`6`, click `Digital Only`, or `Skip / Discard`.
   - **Multi-keeper group burst**: compare thumbnails in the **Pending Keepers Filmstrip** (`ArrowLeft` / `ArrowRight`), pick the **1** pose to print (`1`–`6`)—with the burst checkbox enabled, all other waiting keepers in that group auto-queue as **Digital Only** to Zenfolio—or press `A` / click **All Digital Only**.
5. `src/print_worker.py` paces one 4x6" copy at a time (~41s/print), tracks persistent paper tray (`18`) and ink ribbon (`54`) counts in SQLite, and auto-pauses before feeding when empty.
6. `src/zenfolio_worker.py` uploads confirmed keepers asynchronously to the single event Zenfolio gallery without ever slowing down printing.

## Customizing Overlays (`build_overlays.py`)
Generate distinct landscape (`1800x1200`) and portrait (`1200x1800`) transparent PNG overlays from `config.json` (`overlay_branding`):
```bat
%LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe build_overlays.py --title "HOLIDAY PARTY 2026" --subtitle "DECEMBER 2026"
```
Need to design custom overlays in Photoshop or Canva? Generate red/green CP1500 overspray & safe-zone template guides:
```bat
%LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe build_overlays.py --template-guide
```

## Quick Start
1. Run `setup_laptop.bat` (creates `%LOCALAPPDATA%\PartyPrintBooth\.venv`, installs `requirements.txt`, copies `config.example.json` to `config.json`, and checks Windows printers).
2. Edit `config.json` with your Zenfolio credentials and set `"dry_run": false` for live printing.
3. Verify Canon SELPHY CP1500 borderless settings:
   ```bat
   %LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe list_printers.py
   ```
4. Verify Zenfolio connectivity:
   ```bat
   %LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe test_zenfolio.py --upload-test
   ```
5. Double-click `run_booth.bat` to start the server and open the HUD.

## Testing Offline (Dry-Run Mode)
Set `"dry_run": true` in `config.json`, start `run_booth.bat`, and run:
```bat
%LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe mock_shoot.py --group-burst 4 --label "Table 4"
```
Or test direct digital-only ingestion:
```bat
%LOCALAPPDATA%\PartyPrintBooth\.venv\Scripts\python.exe mock_shoot.py --count 2 --digital-only
```
