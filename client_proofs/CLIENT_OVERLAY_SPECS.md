# Custom Photo Booth Print Overlay Specifications (4x6" Borderless)

## 1. Ready-to-Send Spec Message for Client / Designer

> **Photo Booth Print Frame Specs (Plaid Holiday Party - 12.04.2026)**
>
> Because guests take both horizontal group shots and vertical portraits, please provide **two separate transparent PNG files** (so text and logos stay upright and properly proportioned on both orientations):
>
> 1. **Horizontal (6" x 4" Landscape)**: **`1800 x 1200 px`** (`300 DPI`, `RGBA` PNG with **Transparent Background**)
> 2. **Vertical (4" x 6" Portrait)**: **`1200 x 1800 px`** (`300 DPI`, `RGBA` PNG with **Transparent Background**)
>
> **Important Bleed & Safe-Zone Rules (Canon SELPHY Dye-Sublimation Printer):**
> - **Transparent Photo Window**: Leave the central photo area **100% transparent** (no white or solid background layer!).
> - **Borderless Trim Zone (Red Zone in Guide)**: Dye-sublimation borderless printing trims roughly **`48 px`** off the long edges and **`26 px`** off the short edges. Background bars/footers *should* bleed all the way to the outer canvas edge (`x = 0..W`, `y = H`), **but never place logos or text in the outer rim**.
> - **Logo & Text Safe Box (Green Dashed Box in Guide)**:
>   - **Horizontal (`1800 x 1200`)**: Keep all text & logos at least **`96 px`** from left/right edges and **`64 px`** from top/bottom edges.
>   - **Vertical (`1200 x 1800`)**: Keep all text & logos at least **`96 px`** from left/right edges and **`84 px`** from top/bottom edges (keep the bottom footer compact - under ~180 px tall - so outfits aren't covered).
> - **Minimum Line Weight**: Keep decorative hairlines/strokes at least **`2.5 - 3 px`** thick at `1800x1200` so fine details print crisply.
> - **Official Plaid Palette**: `#00172E` (Midnight Ink), `#02294B` (Deep Navy), `#0B7BBC` (Cobalt), `#2097D0` (Cyan), `#10D1B7` (Mint), `#CCCCFF` (Ice Lavender), `#FFFFFF` (White).
>
> **Starter Files Included (`template_kit/`):**
> - `Plaid_Booth_Starter_Horizontal_1800x1200.svg` & `Plaid_Booth_Starter_Vertical_1200x1800.svg` (drag straight into **Figma** or **Canva**!)
> - `SafeZone_Guide_Horizontal_1800x1200.png` & `SafeZone_Guide_Vertical_1200x1800.png` (drop onto top layer in Photoshop/Illustrator/Canva)

---

## 2. Exporting from Canva or Figma

### Canva Steps
1. Create two custom-size designs: **`1800 x 1200 px`** and **`1200 x 1800 px`**.
2. Upload `Plaid_Booth_Starter_Horizontal_1800x1200.svg` / `Vertical_1200x1800.svg` (or overlay `SafeZone_Guide_*.png` on top while designing).
3. **Delete the red/green guide layer** (`DELETE_BEFORE_EXPORT_SafeZone_Guides`) and ensure no solid page background is blocking the photo window.
4. Click **Share -> Download**:
   - **File type**: `PNG`
   - **Size**: `1x` (`1800 x 1200 px` and `1200 x 1800 px`)
   - **Check `[x] Transparent background`** (Canva Pro - essential so guests aren't covered by a white rectangle!).

### Figma Steps
1. Drag `Plaid_Booth_Starter_Horizontal_1800x1200.svg` and `Plaid_Booth_Starter_Vertical_1200x1800.svg` onto your Figma canvas.
2. Customize typography, colors, or artwork inside `Sample_Brand_Frame_Editable`.
3. Hide or delete the `DELETE_BEFORE_EXPORT_SafeZone_Guides` group.
4. Select the root `1800x1200` (and `1200x1800`) Frame, verify **Fill** is unchecked / `Show in exports` is OFF so the photo window stays transparent, and click **Export -> PNG (`1x`)**.

---

## 3. Tanner's 10-Second Drop-In & Pre-Event Check

1. Copy the client's two exported PNGs into `assets/` (replacing the existing files):
   - Horizontal (`1800x1200`) -> `assets/overlay.png`
   - Vertical (`1200x1800`) -> `assets/overlay_portrait.png`
2. Run the non-destructive validator & proof generator:
   ```bat
   python build_overlays.py --verify-custom
   ```
   *(Never overwrites `assets/overlay*.png`; verifies exact orientation, 3:2 / 2:3 aspect ratio, and central transparent photo window, and renders two test proofs into `client_proofs/Custom_Overlay_Proof_Horizontal_6x4.jpg` and `client_proofs/Custom_Overlay_Proof_Vertical_4x6.jpg`!)*
3. Open both generated `.jpg` proofs in `client_proofs/` (and run 1 physical CP1500 test print!).
   - Keep `"bleed_shrink_percent": 0.0` in `config.json` when using full-bleed grounded footers built from the starter kit.
   - Only raise `"bleed_shrink_percent"` (`1.5` to `2.5`) if a client sends a floating-logo overlay whose text sits closer than `50 px` to the raw canvas edge without a full-bleed bar.
