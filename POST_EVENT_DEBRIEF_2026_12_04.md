# Post-Event Debrief & Desktop Redesign Notes — Plaid Holiday Party (12.04.2026)

This document captures exact telemetry, hardware/Windows 11 findings, overlay adjustments, and HUD/workflow lessons learned onsite on **12.04.2026** (`party-print-booth` branch) so continued development on the desktop PC starts with full context.

---

## 1. Event Telemetry Summary (`data/booth.db` & `shoot_folders/`)

- **Booth Jobs Ingested**: `47` total rows in `data/booth.db` (`48` files each in `shoot_folders/originals/` and `shoot_folders/framed/`).
- **Zenfolio Sync**: `44` keepers uploaded (`zenfolio_status = 'uploaded'`), `3` discarded/skipped (`0` unrecovered upload errors).
  - *Note*: Re-exporting already-ingested shots (`IMG_0941`, `IMG_0955`, `IMG_1044`, `IMG_1046`) from Lightroom to bring them back onto the HUD for printing caused duplicate copies to upload to Zenfolio.
- **Printing**:
  - `17` booth-tracked prints completed (`15` × 1-copy jobs + `1` × 2-copy job `#0007_IMG_0960`, plus `1` cancelled errored job `#0004_IMG_0941` from before the PC reboot).
  - `2` manual Windows prints post-reboot (Windows Test Page + 1 Zenfolio download) = **`19` physical print attempts** across an 18-sheet RP-108 tray.
  - Final `booth_state`: `tray_remaining = 1`, `ribbon_remaining = 37`, `total_prints_tonight = 17`, `queue_paused = 0`.
- **Lightroom Star Ratings**: `rating = 0` across all `47` jobs — in live practice, batch culling and exporting without pre-starring was the natural workflow.
- **Where Raw & Synced Files Live**:
  - `48` composited/original JPEGs (`shoot_folders/originals/`, `shoot_folders/framed/`) and `data/booth.db` are in `G:\My Drive\Personal Projects\Headshot Booth Project\` (synced via Google Drive).
  - `23` tethered `.CR3` RAW captures (`557.6 MB`) remain on the shooting laptop's local SSD at `C:\Users\tscho\Pictures\Photobooth\Holiday Party` alongside `C:\Users\tscho\Pictures\Lightroom\Local LrC Catalog\Local LrC Catalog.lrcat`.

---

## 2. Printing & Windows 11 Driver Lessons

- **Windows 11 `Microsoft IPP Class Driver` Spooler Crash (`Win32 Error 14007`)**:
  - Canon does not provide a standalone Windows 11 driver for the **SELPHY CP1500**; Windows binds `Microsoft IPP Class Driver` (`MS_XPS_PROC` -> `PWGRRenderFilter.dll`) on `USB002`.
  - After the laptop sat idle/on battery between initial `4:55 PM` setup and the first `7:53 PM` print attempt, `PWGRRenderFilter.dll` crashed on every print job (both booth GDI and manual Windows Photos / Test Page) with `PrintService/Admin Event 372: Win32 error 14007 (0 bytes printed)`.
  - Power-cycling the SELPHY alone did **not** clear the Windows spooler error; a **full Windows reboot** cleared the spooler activation context, after which all subsequent prints (`Event 307`) succeeded.
- **Direct IPP-over-USB Discovery (Future Driverless Fallback)**:
  - Verified onsite that the SELPHY CP1500 (`VID_04A9&PID_3302`, firmware `1.0.8.0`) exposes a non-admin Mopria IPP 2.0 USB interface (`GUID {f2f40381-f46d-4e51-bce7-62de6cf2d098}`) accepting `document-format = image/jpeg` with `0,0,0,0` borderless margins (`Validate-Job` returned `HTTP/1.1 200 OK` / IPP `0x0000`) and reporting live `printer-state` / `printer-state-reasons` (`media-ready = jpn_hagaki_100x148mm`).
  - *Action*: Consider adding direct IPP-over-USB (`image/jpeg`) as a toggleable or automatic fallback when WinSpool / `Microsoft IPP Class Driver` fails with `14007` or hangs.
- **Real Print Cycle Time (`65–73s` vs `41s`)**:
  - Timestamps on consecutive completed prints (`Jobs 29..34` and `Jobs 39..48`) averaged **65–70 seconds per sheet** end-to-end because `MS_XPS_PROC` spends ~24s rendering and transferring PWG raster before/around the ~41s thermal dye-sub pass.
  - *Action*: Update `printer.seconds_per_print` default (or split spool-render vs thermal-pass timing) so HUD Queue ETA reflects real throughput.
- **False-Positive `[BORDERLESS OK]` & Tray Counter Drift**:
  - `GetDeviceCaps` reported `offset=0,0` (`1748x1181` px @ 300 DPI) even while Windows `PrintTicketXML` still had `<psk:PageBorderless><psk:Option name="psk:None"/></psk:PageBorderless>`.
  - Printing 2 manual sheets outside the HUD caused the physical 18-sheet RP-108 cassette to run out 2 prints ahead of `booth_state.tray_remaining`.
  - *Action*: Inspect `PrintTicketXML` `PageBorderless` in `list_printers.py` / health probes, and keep tray/ribbon adjustment one click away on the HUD.

---

## 3. HUD & Operator Workflow Lessons (Desktop Redesign Priorities)

1. **Multi-Group Batch Export vs. `chk-burst-digital` Trap**:
   - Exporting `10–15` photos across multiple groups at once (e.g. `Jobs 12..26` around `9:07 PM`) placed all `15` into `pending_copies`.
   - Clicking `1 PRINT` on one photo while `"Also upload other N waiting keepers to Zenfolio (0 prints)"` (`chk-burst-digital`) was checked by default silently swept the other `14` waiting photos from different groups into `Digital Only` and cleared the waiting filmstrip.
   - *Fix*: Default `chk-burst-digital` to **OFF**, or auto-cluster bursts by EXIF capture timestamp (`<= 20s` gap) so confirming one group never sweeps unrelated groups out of the review strip.
2. **Duplicate Ingest & Duplicate Zenfolio Uploads**:
   - Re-exporting `IMG_0941`, `IMG_0955`, `IMG_1044`, `IMG_1046` from Lightroom to pull them back onto the HUD for printing uploaded duplicate copies to Zenfolio.
   - *Fix*: Detect existing jobs by original camera filename stem / content hash in `/api/ingest-keeper` and focus/re-queue the existing job without re-uploading a duplicate to Zenfolio.
3. **Easier Print/Reprint Controls & Full-Session Gallery Grid**:
   - Searching a 60-item sidebar list and clicking `+1 Copy` multiple times was clunky during live service.
   - *Fix*: Add direct `- / count / +` (or `1 2 3`) copy buttons on cards, filename search (e.g. `IMG_1048`), and a full-session gallery grid view.
4. **Standalone Post-Event Batch Framer CLI**:
   - Add a simple script (e.g. `frame_batch.py --input <dir> --output <dir>`) reusing `src/compositor.py` so an entire folder of culled JPEGs can be cropped (`3:2` / `2:3` @ `300 DPI`) and framed with `assets/overlay.png` / `assets/overlay_portrait.png` offline after an event without running Lightroom HTTP exports.

---

## 4. Client Frame / Compositor Lessons

- **Sideways Portrait PNGs**:
  - The client's `Vertical.png` inside `photoframefiles.zip` was exported sideways on a `1800x1200` horizontal canvas with the `PLAID` logo rotated 90° along the right edge. It was losslessly transposed 90° clockwise (`1200x1800`) onsite.
  - *Fix*: Add orientation auto-detection / 1-click rotation in `build_overlays.py --verify-custom` (or an admin helper).
- **Thick 4-Sided Borders Encroaching on Faces**:
  - The raw client frame border was `163 px` (`0.54"`, eating `27.2%` of width/height), cropping into guests' heads/faces when overlaid onto a full-bleed `3:2` crop.
  - Slimmed onsite via 9-slice `LANCZOS` resampling down to `96 px` in [assets/overlay.png](assets/overlay.png) and [assets/overlay_portrait.png](assets/overlay_portrait.png) (raw originals archived in `assets/client_frames_raw/`, prior built-in overlays backed up in `assets/backup_plaid_holiday/`).
  - *Fix*: Add a `"photo_fit": "window"` compositor mode in `src/compositor.py` that scales the photo into the overlay's transparent inner aperture (+ slight bleed under the border) so thick client borders never cover faces.

---

## 5. Storage Reliability (`booth.db` on Google Drive) & Venv Testing

- Keeping live SQLite `data/booth.db` inside `G:\My Drive\...` caused transient `sqlite3.OperationalError: disk I/O error` while Google Drive synced `shoot_folders/` (`Job #8` hit this once during Zenfolio upload bookkeeping, requiring a manual retry).
- *Fix*: Store the live SQLite database on local SSD (e.g. `%LOCALAPPDATA%\PartyPrintBooth\booth.db`) with periodic background backup snapshots copied to the project folder.
- **Unit Test Dependencies on Fresh Laptop Venvs**: `requirements.txt` does not currently include `httpx` / `httpx2` required by `starlette.testclient`, so `tests/test_party_booth.py` fails to import `TestClient` on a fresh `setup_laptop.bat` Python 3.14 venv. Add `httpx` (or pin compatible `starlette`/`fastapi` test deps) in `requirements.txt`, and include `-W ignore::DeprecationWarning:fastapi.telemetry._api` when running with `-W error::DeprecationWarning` for `opentelemetry._logs`.

---

## 6. Post-Event Deliverable Wrap-Up & Print Findings (12.09–12.10.2026)

- **Client Deliverables Completed**:
  - Batch-framed all `50` culled/edited portraits via `frame_batch.py --fit window` (`C:\Users\tscho\Desktop\Plaid Party\Portraits_Framed\`), uploaded `Plaid_Holiday_Party_001.jpg`–`050.jpg` to `https://www.tannerscholten.com/p143105713` (`PhotoSet 143105713`), ordered `4x6` physical prints via Snapfish (with Auto-Enhance turned OFF), and delivered gallery links to client.
  - Completed repo items from debrief: `photo_fit="window"` + `extend_opaque_border` in `src/compositor.py`, standalone `frame_batch.py`, `httpx>=0.27.0` in `requirements.txt`, and updated default gallery URL `https://www.tannerscholten.com/p143105713`.
- **SELPHY CP1500 Physical Borderless Crop Measurement (`148 px` / `8.2%` Vertical Loss)**:
  - Test print of `print_safe/003_Seattle_Holiday_Party_2026-100.jpg` (`1200x1800`, `1.2%` bleed inset) on CP1500 (`Japanese Postcard` `100x148 mm`, `Borderless: On`, `Scaling: None`) trimmed at `y = 67 px` (`5.7 mm`) from top and `y = 1719 px` (`81 px` / `6.9 mm`) from bottom (`148 px` / `8.2%` total vertical loss: `24 px` from `2:3` -> `100:148` aspect ratio + ~`124 px` from CP1500 ~`7%` borderless firmware zoom across tear-off perforations).
  - *Phase 2 Action*: `compositor.bleed_shrink_percent` (`3.0%` cap) is sufficient for optical `4x6` lab trim (`1.2%` inset leaves `47 px` / `4.0 mm` below `PLAID` icon) but too small for 4-sided frames on SELPHY CP1500, which needs ~`5.2–5.5%` inset or dedicated SELPHY `100x148 mm` pre-padded rasterization in `src/print_worker.py`.
- **Color Management & Lab Print Note**:
  - Snapfish enables AI `Enhance` by default, washing out edited night portraits while leaving solid border graphics unchanged; always disable Auto-Enhance in lab upload preferences.
  - *Phase 2 Action*: Preserve/embed explicit `sRGB IEC61966-2.1` ICC profile bytes inside `_atomic_save_jpeg()` in `src/compositor.py` (currently saves untagged RGB `icc_profile=None`).
