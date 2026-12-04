"""Generate Anthropologie-inspired whimsical Plaid Holiday keepsake 300-DPI RGBA overlays.

Combines official Plaid client assets and palette (#00172E, #02294B, #0B7BBC, #2097D0,
#10D1B7, #CCCCFF, #FFFFFF; Logo-1-BW.png horizontal & Logo-2-BW.png stacked marks) with
an elevated, nostalgic, playful Anthropologie-inspired holiday keepsake aesthetic:
- Editorial serif + charming italic typography (Palatino / Baskerville / Garamond / Georgia)
- Keepsake postage-stamp scalloped corners & colorful bead-stitch border inside the 3% safe zone
- Whimsical curved winter botanical sprigs with lavender snow-berries & mid-century starbursts
- Softly feathered midnight-velvet bottom footer with playful scalloped jewel-tone trim
- Separate purpose-built layouts for 1800x1200 Landscape and 1200x1800 Portrait (~9.5% compact
  bottom footer so party outfits remain unobstructed), 100% alpha=0 center & outer bleed rim.

CLI Usage:
    python build_overlays.py
    python build_overlays.py --template-guide
    python build_overlays.py --title "Plaid Holiday Party" --subtitle "12.04.2026"
"""

from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageColor, ImageDraw, ImageFont

from src.config import Config, PROJECT_ROOT, config as default_config

DEFAULT_BRANDING: Dict[str, Any] = {
    "title": "Plaid Holiday Party",
    "subtitle": "12.04.2026",
    "logo_path": "assets/print_assets/Logo-1-BW.png",
    "logo_portrait_path": "assets/print_assets/Logo-2-BW.png",
    "logo_tint": "#FFFFFF",
    "text_color": "#FFFFFF",
    "subtitle_color": "#10D1B7",
    "accent_color": "#2097D0",
    "secondary_accent_color": "#CCCCFF",
    "scrim_color": "#00172E",
    "panel_color": "#02294B",
    "bottom_scrim": True,
    "border_frame": True,
}

# Canon SELPHY CP1500 physical overspray crop on 1800x1200 / 1200x1800 @ 300 DPI:
OVERSPRAY_LONG_PX = 48
OVERSPRAY_SHORT_PX = 26

_DATE_DOT_RE = re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{2,4})$")


def _parse_rgba(
    color_str: Optional[str],
    fallback: Tuple[int, int, int, int],
) -> Tuple[int, int, int, int]:
    if not color_str:
        return fallback
    try:
        rgb = ImageColor.getrgb(str(color_str).strip())
        if len(rgb) == 4:
            return (int(rgb[0]), int(rgb[1]), int(rgb[2]), int(rgb[3]))
        return (int(rgb[0]), int(rgb[1]), int(rgb[2]), 255)
    except Exception:
        return fallback


def _with_alpha(rgb: Tuple[int, int, int, int], alpha: int) -> Tuple[int, int, int, int]:
    return (rgb[0], rgb[1], rgb[2], max(0, min(255, int(alpha))))


def _lerp_rgb(
    c1: Tuple[int, int, int, int],
    c2: Tuple[int, int, int, int],
    t: float,
    alpha: int,
) -> Tuple[int, int, int, int]:
    u = max(0.0, min(1.0, float(t)))
    r = round(c1[0] + (c2[0] - c1[0]) * u)
    g = round(c1[1] + (c2[1] - c1[1]) * u)
    b = round(c1[2] + (c2[2] - c1[2]) * u)
    return (r, g, b, max(0, min(255, int(alpha))))


def _font_search_dirs() -> List[Path]:
    dirs: List[Path] = []
    windir = os.environ.get("WINDIR") or r"C:\Windows"
    dirs.append(Path(windir) / "Fonts")
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        dirs.append(Path(local_app) / "Microsoft" / "Windows" / "Fonts")
    dirs.extend(
        [
            Path("/usr/share/fonts/truetype/dejavu"),
            Path("/usr/share/fonts/TTF"),
            Path("/System/Library/Fonts/Supplemental"),
        ]
    )
    return [d for d in dirs if d.is_dir()]


def _load_font(candidates: Sequence[str], size_px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_dirs = _font_search_dirs()
    for name in candidates:
        for d in font_dirs:
            fp = d / name
            if fp.is_file():
                try:
                    return ImageFont.truetype(str(fp), size=max(8, int(size_px)))
                except Exception:
                    continue
        try:
            return ImageFont.truetype(name, size=max(8, int(size_px)))
        except Exception:
            continue

    try:
        return ImageFont.load_default(size=max(8, int(size_px)))
    except TypeError:
        return ImageFont.load_default()


def _load_editorial_bold_serif(size_px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return _load_font(
        ("palab.ttf", "constanb.ttf", "georgiab.ttf", "GARABD.TTF", "BASKVILL.TTF", "DejaVuSerif-Bold.ttf"),
        size_px,
    )


def _load_nostalgic_italic_serif(size_px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return _load_font(
        ("palai.ttf", "constani.ttf", "georgiai.ttf", "GARAIT.TTF", "pala.ttf", "DejaVuSerif-Italic.ttf"),
        size_px,
    )


def _load_editorial_regular_serif(size_px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return _load_font(
        ("pala.ttf", "BASKVILL.TTF", "GARA.TTF", "constan.ttf", "georgia.ttf", "DejaVuSerif.ttf"),
        size_px,
    )


def _load_ui_sans(size_px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return _load_font(
        ("segoeuib.ttf", "segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"),
        size_px,
    )


def trim_and_tint_logo(
    logo_path: Optional[Path],
    max_w: int,
    max_h: int,
    tint_color: Optional[str] = "#FFFFFF",
) -> Optional[Image.Image]:
    """Load RGBA logo, auto-crop transparent padding via alpha.getbbox(), tint, and LANCZOS scale.

    Uses channel merging (Image.getchannel('A') + Image.merge) rather than deprecated
    Image.getdata(), preserving 100% smooth anti-aliased edges with zero warnings.
    """
    if logo_path is None or not logo_path.is_file():
        return None
    try:
        with Image.open(logo_path) as src:
            src.load()
            rgba = src.convert("RGBA")
    except Exception:
        return None

    alpha = rgba.getchannel("A")
    bbox = alpha.getbbox()
    if bbox is None:
        return None

    rgba = rgba.crop(bbox)
    alpha = alpha.crop(bbox)

    clean_tint = (tint_color or "").strip()
    if clean_tint and clean_tint.lower() not in ("none", "original", "false"):
        tr, tg, tb, ta = _parse_rgba(clean_tint, (255, 255, 255, 255))
        if ta < 255:
            alpha = alpha.point(lambda a: (a * ta) // 255)
        cw, ch = rgba.size
        rgba = Image.merge(
            "RGBA",
            (
                Image.new("L", (cw, ch), tr),
                Image.new("L", (cw, ch), tg),
                Image.new("L", (cw, ch), tb),
                alpha,
            ),
        )

    if rgba.width <= 0 or rgba.height <= 0:
        return None

    scale = min(max_w / rgba.width, max_h / rgba.height)
    nw = max(1, round(rgba.width * scale))
    nh = max(1, round(rgba.height * scale))
    return rgba.resize((nw, nh), Image.Resampling.LANCZOS)


# --- Vector Motifs: Starbursts, Winter Botanicals & Scalloped Keepsake Borders ---


def _draw_nostalgic_starburst(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    r_vert: float,
    r_horiz: float,
    r_diag: float,
    r_waist: float,
    fill_main: Tuple[int, int, int, int],
    fill_core: Optional[Tuple[int, int, int, int]] = None,
) -> None:
    """Mid-century elongated 8-point holiday starburst twinkle."""
    pts: List[Tuple[float, float]] = []
    for i in range(16):
        ang = i * (math.pi / 8.0) - (math.pi / 2.0)  # i=0 points straight up
        if i in (0, 8):
            r = r_vert
        elif i in (4, 12):
            r = r_horiz
        elif i % 2 == 0:
            r = r_diag
        else:
            r = r_waist
        pts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))
    draw.polygon(pts, fill=fill_main)
    if fill_core is not None:
        cr = r_waist * 1.35
        draw.ellipse((cx - cr, cy - cr, cx + cr, cy + cr), fill=fill_core)


def _draw_leaf(
    draw: ImageDraw.ImageDraw,
    bx: float,
    by: float,
    angle_rad: float,
    length: float,
    half_width: float,
    fill: Tuple[int, int, int, int],
    vein_fill: Optional[Tuple[int, int, int, int]] = None,
) -> None:
    """Draw a delicate pointed winter botanical leaf extending from (bx, by)."""
    pts: List[Tuple[float, float]] = []
    ca, sa = math.cos(angle_rad), math.sin(angle_rad)
    pa, psa = -sa, ca
    steps = 10
    for side in (+1, -1):
        rng = range(steps + 1) if side == +1 else range(steps - 1, 0, -1)
        for k in rng:
            t = k / steps
            # Plump mid-leaf profile tapering gracefully at stem and tip
            bulge = math.sin(t * math.pi) * (1.0 - 0.22 * t)
            along = t * length
            perp = side * half_width * bulge
            px = bx + ca * along + pa * perp
            py = by + sa * along + psa * perp
            pts.append((px, py))
    draw.polygon(pts, fill=fill)
    if vein_fill is not None:
        tx = bx + ca * (length * 0.78)
        ty = by + sa * (length * 0.78)
        draw.line([(bx, by), (tx, ty)], fill=vein_fill, width=2)


def _quad_bezier(
    p0: Tuple[float, float],
    p1: Tuple[float, float],
    p2: Tuple[float, float],
    t: float,
) -> Tuple[float, float]:
    u = 1.0 - t
    x = u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0]
    y = u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1]
    return (x, y)


def _draw_corner_botanical_cluster(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    sx: int,
    sy: int,
    scale: float,
    mint: Tuple[int, int, int, int],
    cyan: Tuple[int, int, int, int],
    cobalt: Tuple[int, int, int, int],
    lavender: Tuple[int, int, int, int],
    snow: Tuple[int, int, int, int],
) -> None:
    """Whimsical Anthropologie-style winter botanical sprig + snow-berries + starbursts."""
    # 1. Horizontal-leaning botanical stem arcing gently along top/bottom rail
    p0 = (cx + sx * 14 * scale, cy + sy * 14 * scale)
    p1_h = (cx + sx * 68 * scale, cy + sy * 6 * scale)
    p2_h = (cx + sx * 138 * scale, cy + sy * 20 * scale)
    h_pts = [_quad_bezier(p0, p1_h, p2_h, k / 18.0) for k in range(19)]
    draw.line(h_pts, fill=_with_alpha(mint, 225), width=max(2, round(2.6 * scale)))

    # 2. Vertical-leaning companion sprig arcing gently down/up side rail
    p1_v = (cx + sx * 6 * scale, cy + sy * 62 * scale)
    p2_v = (cx + sx * 18 * scale, cy + sy * 122 * scale)
    v_pts = [_quad_bezier(p0, p1_v, p2_v, k / 18.0) for k in range(19)]
    draw.line(v_pts, fill=_with_alpha(cyan, 215), width=max(2, round(2.4 * scale)))

    # Leaves along horizontal sprig
    vein = _with_alpha(snow, 150)
    for t_pos, side_sign, l_len, col in [
        (0.28, +1, 26 * scale, cyan),
        (0.46, -1, 24 * scale, mint),
        (0.64, +1, 23 * scale, mint),
        (0.82, -1, 19 * scale, cobalt),
        (0.98, 0, 21 * scale, mint),
    ]:
        bx, by = _quad_bezier(p0, p1_h, p2_h, t_pos)
        bx2, by2 = _quad_bezier(p0, p1_h, p2_h, min(1.0, t_pos + 0.04))
        tangent = math.atan2(by2 - by, bx2 - bx)
        ang = tangent + side_sign * sx * sy * 0.68
        _draw_leaf(draw, bx, by, ang, l_len, l_len * 0.27, _with_alpha(col, 222), vein)

    # Leaves along vertical sprig
    for t_pos, side_sign, l_len, col in [
        (0.32, -1, 24 * scale, mint),
        (0.55, +1, 22 * scale, cyan),
        (0.78, -1, 19 * scale, cobalt),
        (0.98, 0, 19 * scale, cyan),
    ]:
        bx, by = _quad_bezier(p0, p1_v, p2_v, t_pos)
        bx2, by2 = _quad_bezier(p0, p1_v, p2_v, min(1.0, t_pos + 0.04))
        tangent = math.atan2(by2 - by, bx2 - bx)
        ang = tangent + side_sign * sx * sy * 0.68
        _draw_leaf(draw, bx, by, ang, l_len, l_len * 0.27, _with_alpha(col, 218), vein)

    # Plump winter snow-berries clustered near the corner stem knot
    berry_offsets = [
        (12 * scale, 12 * scale, 5.8 * scale, lavender),
        (23 * scale, 9 * scale, 4.6 * scale, snow),
        (9 * scale, 23 * scale, 4.6 * scale, mint),
        (21 * scale, 21 * scale, 3.8 * scale, lavender),
    ]
    for ox, oy, br, bcol in berry_offsets:
        bcx = cx + sx * ox
        bcy = cy + sy * oy
        draw.ellipse((bcx - br, bcy - br, bcx + br, bcy + br), fill=_with_alpha(bcol, 245))
        hr = br * 0.32
        draw.ellipse(
            (bcx - br * 0.35 - hr, bcy - br * 0.35 - hr, bcx - br * 0.35 + hr, bcy - br * 0.35 + hr),
            fill=_with_alpha(snow, 250),
        )

    # Nostalgic mid-century holiday starbursts & tiny snow dots tucked into corner pocket
    _draw_nostalgic_starburst(
        draw,
        cx + sx * 48 * scale,
        cy + sy * 44 * scale,
        r_vert=19 * scale,
        r_horiz=12 * scale,
        r_diag=6.5 * scale,
        r_waist=2.4 * scale,
        fill_main=_with_alpha(snow, 242),
        fill_core=_with_alpha(mint, 250),
    )
    _draw_nostalgic_starburst(
        draw,
        cx + sx * 102 * scale,
        cy + sy * 36 * scale,
        r_vert=11 * scale,
        r_horiz=7.5 * scale,
        r_diag=4.0 * scale,
        r_waist=1.6 * scale,
        fill_main=_with_alpha(lavender, 232),
    )
    _draw_nostalgic_starburst(
        draw,
        cx + sx * 36 * scale,
        cy + sy * 92 * scale,
        r_vert=10 * scale,
        r_horiz=7.0 * scale,
        r_diag=3.6 * scale,
        r_waist=1.5 * scale,
        fill_main=_with_alpha(mint, 228),
    )

    # Delicate drifting snow-pearl dots
    for dx, dy, dr, dcol in [
        (74 * scale, 28 * scale, 2.5 * scale, snow),
        (154 * scale, 18 * scale, 2.6 * scale, lavender),
        (28 * scale, 68 * scale, 2.3 * scale, snow),
        (68 * scale, 62 * scale, 2.0 * scale, cyan),
    ]:
        px, py = cx + sx * dx, cy + sy * dy
        draw.ellipse((px - dr, py - dr, px + dr, py + dr), fill=_with_alpha(dcol, 220))


def _draw_keepsake_scallop_stitch_border(
    draw: ImageDraw.ImageDraw,
    W: int,
    H: int,
    ss: int,
    m_outer: int,
    m_inner: int,
    mint: Tuple[int, int, int, int],
    lavender: Tuple[int, int, int, int],
    cyan: Tuple[int, int, int, int],
    cobalt: Tuple[int, int, int, int],
    snow: Tuple[int, int, int, int],
    footer_top_y: Optional[int] = None,
) -> None:
    """Postage-stamp double hairline + colorful embroidered bead-stitch border."""
    palette_cycle = [
        _with_alpha(mint, 232),
        _with_alpha(lavender, 232),
        _with_alpha(cyan, 228),
        _with_alpha(cobalt, 225),
    ]

    # 1. Outer crisp periwinkle-lavender keepsake border with rounded corners
    draw.rounded_rectangle(
        (m_outer, m_outer, W - m_outer, H - m_outer),
        radius=14 * ss,
        outline=_with_alpha(lavender, 210),
        width=2 * ss,
    )

    # 2. Inner delicate cyan-mint frame rule
    y_inner_bottom = H - m_inner
    draw.rounded_rectangle(
        (m_inner, m_inner, W - m_inner, y_inner_bottom),
        radius=10 * ss,
        outline=_with_alpha(cyan, 165),
        width=max(2, round(1.3 * ss)),
    )

    # 3. Playful alternating colorful stitch beads & micro-diamonds between outer and inner rules
    m_mid = (m_outer + m_inner) / 2.0
    step_px = 26 * ss
    corner_pad = 30 * ss

    # Top & Bottom horizontal bead runs
    idx = 0
    x = m_outer + corner_pad
    while x <= W - m_outer - corner_pad:
        col = palette_cycle[idx % len(palette_cycle)]
        for y_pos in (m_mid, H - m_mid):
            if idx % 2 == 0:
                r = 2.5 * ss
                draw.ellipse((x - r, y_pos - r, x + r, y_pos + r), fill=col)
            else:
                rx, ry = 4.2 * ss, 2.4 * ss
                draw.polygon([(x, y_pos - ry), (x + rx, y_pos), (x, y_pos + ry), (x - rx, y_pos)], fill=col)
                # Tiny stitch dash flanking diamond
                draw.line([(x - 9 * ss, y_pos), (x - 6 * ss, y_pos)], fill=_with_alpha(snow, 150), width=ss)
                draw.line([(x + 6 * ss, y_pos), (x + 9 * ss, y_pos)], fill=_with_alpha(snow, 150), width=ss)
        x += step_px
        idx += 1

    # Left & Right vertical bead runs
    y = m_outer + corner_pad
    y_stop = (footer_top_y - 12 * ss) if footer_top_y is not None else (H - m_outer - corner_pad)
    while y <= y_stop:
        col = palette_cycle[idx % len(palette_cycle)]
        for x_pos in (m_mid, W - m_mid):
            if idx % 2 == 0:
                r = 2.5 * ss
                draw.ellipse((x_pos - r, y - r, x_pos + r, y + r), fill=col)
            else:
                rx, ry = 2.4 * ss, 4.2 * ss
                draw.polygon([(x_pos, y - ry), (x_pos + rx, y), (x_pos, y + ry), (x_pos - rx, y)], fill=col)
        y += step_px
        idx += 1


def _draw_velvet_footer_scrim_and_scallop_trim(
    base_img: Image.Image,
    ss: int,
    m_outer: int,
    m_inner: int,
    scrim_height: int,
    panel_band_height: int,
    scrim_rgba: Tuple[int, int, int, int],
    panel_rgba: Tuple[int, int, int, int],
    mint: Tuple[int, int, int, int],
    lavender: Tuple[int, int, int, int],
    cyan: Tuple[int, int, int, int],
    cobalt: Tuple[int, int, int, int],
    snow: Tuple[int, int, int, int],
    has_border: bool,
) -> int:
    """Render rich #02294B -> #00172E velvet keepsake footer + playful scalloped jewel trim."""
    W, H = base_img.size
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(layer)

    y_band_bottom = H - m_inner if has_border else (H - m_outer)
    trim_y = H - m_inner - panel_band_height
    x_band_left = m_inner if has_border else (m_outer + 8 * ss)
    x_band_right = W - x_band_left

    # 1. Subtle 20px ambient drop-glow just above the scalloped ribbon (keeps outfits 100% crisp & unhazed!)
    glow_h = 20 * ss
    for gy in range(trim_y - glow_h, trim_y):
        gt = (gy - (trim_y - glow_h)) / max(1, glow_h)
        g_alpha = round(52 * (gt * gt))
        if g_alpha > 0:
            sdraw.line([(x_band_left, gy), (x_band_right, gy)], fill=_with_alpha(scrim_rgba, g_alpha), width=1)

    # 2. Rich midnight-velvet keepsake band inside [trim_y .. y_band_bottom] for high-contrast white logo & text
    band_span = max(1, y_band_bottom - trim_y)
    for y in range(trim_y, y_band_bottom + 1):
        bt = (y - trim_y) / band_span
        alpha = round(212 + 24 * bt)
        if not has_border and (y_band_bottom - y) < 20 * ss:
            alpha = round(alpha * ((y_band_bottom - y) / (20.0 * ss)))
        if alpha <= 0:
            continue
        col = _lerp_rgb(panel_rgba, scrim_rgba, bt, alpha)
        sdraw.line([(x_band_left, y), (x_band_right, y)], fill=col, width=1)

    # 3. Playful multi-color scalloped ric-rac & jewel-dot trim along trim_y
    sdraw.line([(x_band_left, trim_y), (x_band_right, trim_y)], fill=_with_alpha(lavender, 185), width=max(2, round(1.3 * ss)))
    sdraw.line([(x_band_left, trim_y + 3 * ss), (x_band_right, trim_y + 3 * ss)], fill=_with_alpha(cyan, 95), width=max(1, ss))

    cycle = [
        _with_alpha(mint, 245),
        _with_alpha(lavender, 245),
        _with_alpha(cyan, 240),
        _with_alpha(cobalt, 235),
    ]
    scallop_w = 26 * ss
    sc_idx = 0
    sx = float(x_band_left + 14 * ss)
    while sx + scallop_w <= x_band_right - 14 * ss:
        col = cycle[sc_idx % len(cycle)]
        arc_box = (sx, trim_y - 6.5 * ss, sx + scallop_w, trim_y + 6.5 * ss)
        sdraw.arc(arc_box, start=190, end=350, fill=col, width=max(2, round(1.8 * ss)))
        mid_x = sx + scallop_w / 2.0
        dr = 2.1 * ss
        dot_col = _with_alpha(snow, 235) if sc_idx % 2 == 0 else col
        sdraw.ellipse((mid_x - dr, trim_y - 8.5 * ss - dr, mid_x + dr, trim_y - 8.5 * ss + dr), fill=dot_col)
        sx += scallop_w
        sc_idx += 1

    composited = Image.alpha_composite(base_img, layer)
    base_img.paste(composited, (0, 0))
    return trim_y


# --- Editorial Mixed Serif + Italic Title & Playful Date Lockup ---


def _split_editorial_title(title: str) -> Tuple[str, str]:
    """Split 'Plaid Holiday Party' into ('Plaid', 'Holiday Party') for mixed bold+italic styling."""
    clean = (title or "").strip()
    if not clean:
        return ("", "")
    parts = clean.split(None, 1)
    if len(parts) == 1:
        return (parts[0], "")
    return (parts[0], parts[1])


def _draw_shadowed_text(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    text: str,
    font: Any,
    fill: Tuple[int, int, int, int],
    shadow_offset: int,
) -> None:
    if not text:
        return
    sh_alpha = min(195, round(fill[3] * 0.78))
    draw.text((x + shadow_offset, y + shadow_offset), text, font=font, fill=(0, 12, 26, sh_alpha))
    draw.text((x, y), text, font=font, fill=fill)


def _measure_mixed_title(
    draw: ImageDraw.ImageDraw,
    lead: str,
    italic_tail: str,
    bold_font: Any,
    italic_font: Any,
    gap_px: float,
) -> Tuple[float, float, float, float]:
    b_box = draw.textbbox((0, 0), lead, font=bold_font) if lead else (0, 0, 0, 0)
    bw = float(b_box[2] - b_box[0])
    bh = float(b_box[3] - b_box[1])
    if not italic_tail:
        return (bw, bh, bw, 0.0)
    i_box = draw.textbbox((0, 0), italic_tail, font=italic_font)
    iw = float(i_box[2] - i_box[0])
    ih = float(i_box[3] - i_box[1])
    return (bw + gap_px + iw, max(bh, ih), bw, iw)


def _draw_date_or_subtitle(
    draw: ImageDraw.ImageDraw,
    right_or_center_x: float,
    y_top: float,
    subtitle: str,
    font_size: int,
    ss: int,
    mint: Tuple[int, int, int, int],
    lavender: Tuple[int, int, int, int],
    align: str = "right",
) -> float:
    """Render '12 . 04 . 2026' with colorful jewel dots or tracked custom subtitle."""
    clean = (subtitle or "").strip()
    if not clean:
        return 0.0

    font = _load_editorial_bold_serif(font_size)
    m = _DATE_DOT_RE.match(clean)
    if m:
        tokens = [m.group(1), m.group(2), m.group(3)]
        sep_w = 24.0 * ss
        widths = []
        max_h = 0.0
        for tok in tokens:
            tb = draw.textbbox((0, 0), tok, font=font)
            widths.append(float(tb[2] - tb[0]))
            max_h = max(max_h, float(tb[3] - tb[1]))
        total_w = sum(widths) + sep_w * (len(tokens) - 1)
        start_x = (right_or_center_x - total_w) if align == "right" else (right_or_center_x - total_w / 2.0)

        cx = start_x
        for idx, tok in enumerate(tokens):
            _draw_shadowed_text(draw, cx, y_top, tok, font, mint, shadow_offset=2 * ss)
            cx += widths[idx]
            if idx < len(tokens) - 1:
                dot_x = cx + sep_w / 2.0
                dot_y = y_top + max_h * 0.62
                dr = 3.2 * ss
                # Playful lavender diamond separator dot
                draw.polygon(
                    [(dot_x, dot_y - dr), (dot_x + dr, dot_y), (dot_x, dot_y + dr), (dot_x - dr, dot_y)],
                    fill=lavender,
                )
                cx += sep_w
        return max_h

    # Generic custom subtitle with tracked characters
    tracking = 1.6 * ss
    advs = []
    max_h = 0.0
    for ch in clean:
        cb = draw.textbbox((0, 0), ch, font=font)
        adv = draw.textlength(ch, font=font) if hasattr(draw, "textlength") else float(cb[2] - cb[0])
        advs.append(adv)
        max_h = max(max_h, float(cb[3] - cb[1]))
    total_w = sum(advs) + tracking * max(0, len(clean) - 1)
    start_x = (right_or_center_x - total_w) if align == "right" else (right_or_center_x - total_w / 2.0)

    cx = start_x
    for idx, ch in enumerate(clean):
        _draw_shadowed_text(draw, cx, y_top, ch, font, mint, shadow_offset=2 * ss)
        cx += advs[idx] + tracking
    return max_h


def _atomic_save_png(img: Image.Image, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".{dest.name}.tmp.{os.getpid()}.png"
    try:
        img.save(tmp, format="PNG", dpi=(300, 300), optimize=True)
        os.replace(tmp, dest)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def build_landscape_overlay(
    dest_path: Path,
    title: str,
    subtitle: str,
    logo_path: Optional[Path],
    logo_tint: Optional[str],
    text_rgba: Tuple[int, int, int, int],
    subtitle_rgba: Tuple[int, int, int, int],
    accent_rgba: Tuple[int, int, int, int],
    secondary_rgba: Tuple[int, int, int, int],
    scrim_rgba: Tuple[int, int, int, int],
    panel_rgba: Tuple[int, int, int, int],
    bottom_scrim: bool,
    border_frame: bool,
) -> Path:
    """Render 1800x1200 wide horizontal Anthropologie x Plaid holiday keepsake overlay."""
    width, height = 1800, 1200
    ss = 2
    W, H = width * ss, height * ss
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    # Official Plaid jewel tones derived from config + palette
    cobalt = (11, 123, 188, 255)
    cyan = accent_rgba
    mint = subtitle_rgba
    lavender = secondary_rgba
    snow = text_rgba

    m_outer = 40 * ss
    m_inner = 52 * ss
    pad_x = m_inner + 34 * ss
    pad_bottom = m_inner + 16 * ss

    clean_title = (title or "").strip()
    clean_sub = (subtitle or "").strip()
    logo_img = trim_and_tint_logo(logo_path, max_w=236 * ss, max_h=82 * ss, tint_color=logo_tint)
    has_footer = bool(clean_title or clean_sub or logo_img is not None)

    trim_y: Optional[int] = None
    if bottom_scrim and has_footer:
        trim_y = _draw_velvet_footer_scrim_and_scallop_trim(
            img,
            ss=ss,
            m_outer=m_outer,
            m_inner=m_inner,
            scrim_height=195 * ss,
            panel_band_height=108 * ss,
            scrim_rgba=scrim_rgba,
            panel_rgba=panel_rgba,
            mint=mint,
            lavender=lavender,
            cyan=cyan,
            cobalt=cobalt,
            snow=snow,
            has_border=border_frame,
        )

    draw = ImageDraw.Draw(img)
    if border_frame:
        _draw_keepsake_scallop_stitch_border(
            draw, W, H, ss, m_outer, m_inner,
            mint=mint, lavender=lavender, cyan=cyan, cobalt=cobalt, snow=snow,
            footer_top_y=trim_y,
        )
        # Whimsical corner winter botanical sprigs + starbursts in upper corners
        _draw_corner_botanical_cluster(
            draw, m_inner, m_inner, +1, +1, scale=1.0 * ss,
            mint=mint, cyan=cyan, cobalt=cobalt, lavender=lavender, snow=snow,
        )
        _draw_corner_botanical_cluster(
            draw, W - m_inner, m_inner, -1, +1, scale=1.0 * ss,
            mint=mint, cyan=cyan, cobalt=cobalt, lavender=lavender, snow=snow,
        )

    # Wide horizontal footer bar inside [pad_x .. W - pad_x]
    band_bottom = H - pad_bottom
    band_height = 88 * ss
    band_center_y = band_bottom - band_height / 2.0

    if logo_img is not None:
        lx = pad_x
        ly = round(band_center_y - logo_img.height / 2.0)
        img.alpha_composite(logo_img, dest=(lx, ly))
        draw = ImageDraw.Draw(img)

        # Delicate nostalgic starburst divider next to logo
        div_x = lx + logo_img.width + 26 * ss
        draw.line(
            [(div_x, band_center_y - 28 * ss), (div_x, band_center_y - 9 * ss)],
            fill=_with_alpha(lavender, 165),
            width=max(1, ss),
        )
        draw.line(
            [(div_x, band_center_y + 9 * ss), (div_x, band_center_y + 28 * ss)],
            fill=_with_alpha(lavender, 165),
            width=max(1, ss),
        )
        _draw_nostalgic_starburst(
            draw, div_x, band_center_y,
            r_vert=7.5 * ss, r_horiz=5.0 * ss, r_diag=3.0 * ss, r_waist=1.3 * ss,
            fill_main=_with_alpha(mint, 240),
        )

        avail_right_w = float((W - pad_x) - (div_x + 26 * ss))
        right_edge = float(W - pad_x)
        align_mode = "right"
    else:
        avail_right_w = float(W - 2 * pad_x - 120 * ss)
        right_edge = W / 2.0
        align_mode = "center"

    if (clean_title or clean_sub) and avail_right_w > 160:
        lead, tail = _split_editorial_title(clean_title)
        chosen_sz = 36 * ss
        for sz in range(38 * ss, 18 * ss - 1, -2 * ss):
            bf = _load_editorial_bold_serif(sz)
            itf = _load_nostalgic_italic_serif(round(sz * 1.03))
            tw, th, bw, iw = _measure_mixed_title(draw, lead, tail, bf, itf, gap_px=sz * 0.28)
            if tw <= avail_right_w:
                chosen_sz = sz
                break

        bf = _load_editorial_bold_serif(chosen_sz)
        itf = _load_nostalgic_italic_serif(round(chosen_sz * 1.03))
        gap_px = chosen_sz * 0.28
        tw, th, bw, _ = _measure_mixed_title(draw, lead, tail, bf, itf, gap_px=gap_px)

        sub_sz = 20 * ss
        sub_h_est = (sub_sz * 1.15) if clean_sub else 0.0
        total_stack_h = th + ((10 * ss + sub_h_est) if clean_sub else 0.0)
        y_title = band_center_y - total_stack_h / 2.0 - 3 * ss

        tx = (right_edge - tw) if align_mode == "right" else (right_edge - tw / 2.0)
        if lead:
            _draw_shadowed_text(draw, tx, y_title, lead, bf, snow, shadow_offset=3 * ss)
        if tail:
            _draw_shadowed_text(
                draw,
                tx + (bw + gap_px if lead else 0.0),
                y_title,
                tail,
                itf,
                _lerp_rgb(snow, lavender, 0.38, 255),
                shadow_offset=3 * ss,
            )

        # Tiny playful sparkle perched beside title
        if tw + 34 * ss < avail_right_w:
            sp_x = (tx - 16 * ss) if align_mode == "right" else (tx + tw + 16 * ss)
            _draw_nostalgic_starburst(
                draw, sp_x, y_title + th * 0.42,
                r_vert=8.5 * ss, r_horiz=5.5 * ss, r_diag=3.0 * ss, r_waist=1.2 * ss,
                fill_main=_with_alpha(mint, 240),
            )

        if clean_sub:
            _draw_date_or_subtitle(
                draw,
                right_or_center_x=right_edge,
                y_top=y_title + th + 9 * ss,
                subtitle=clean_sub,
                font_size=sub_sz,
                ss=ss,
                mint=mint,
                lavender=lavender,
                align=align_mode,
            )

    final_rgba = img.resize((width, height), Image.Resampling.LANCZOS)
    _atomic_save_png(final_rgba, dest_path)
    return dest_path


def build_portrait_overlay(
    dest_path: Path,
    title: str,
    subtitle: str,
    logo_path: Optional[Path],
    logo_tint: Optional[str],
    text_rgba: Tuple[int, int, int, int],
    subtitle_rgba: Tuple[int, int, int, int],
    accent_rgba: Tuple[int, int, int, int],
    secondary_rgba: Tuple[int, int, int, int],
    scrim_rgba: Tuple[int, int, int, int],
    panel_rgba: Tuple[int, int, int, int],
    bottom_scrim: bool,
    border_frame: bool,
) -> Path:
    """Render 1200x1800 narrow vertical Anthropologie x Plaid holiday keepsake overlay.

    Keeps the bottom caption footer compact (~9.3% height = ~168 px total) so full/3-quarter
    portrait outfits, hands, and drinks remain completely unobstructed while Logo-2-BW.png
    and upright editorial serif/italic typography read crisply at 300 DPI.
    """
    width, height = 1200, 1800
    ss = 2
    W, H = width * ss, height * ss
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    cobalt = (11, 123, 188, 255)
    cyan = accent_rgba
    mint = subtitle_rgba
    lavender = secondary_rgba
    snow = text_rgba

    m_outer = 40 * ss
    m_inner = 52 * ss
    pad_x = m_inner + 26 * ss
    pad_bottom = m_inner + 14 * ss

    clean_title = (title or "").strip()
    clean_sub = (subtitle or "").strip()
    # Compact stacked Logo-2-BW.png (~86x88 px at 1x) on bottom-left inside ~9.5% footer band
    logo_img = trim_and_tint_logo(logo_path, max_w=136 * ss, max_h=88 * ss, tint_color=logo_tint)
    has_footer = bool(clean_title or clean_sub or logo_img is not None)

    trim_y: Optional[int] = None
    if bottom_scrim and has_footer:
        trim_y = _draw_velvet_footer_scrim_and_scallop_trim(
            img,
            ss=ss,
            m_outer=m_outer,
            m_inner=m_inner,
            scrim_height=172 * ss,        # ~9.5% of 1800px height!
            panel_band_height=106 * ss,
            scrim_rgba=scrim_rgba,
            panel_rgba=panel_rgba,
            mint=mint,
            lavender=lavender,
            cyan=cyan,
            cobalt=cobalt,
            snow=snow,
            has_border=border_frame,
        )

    draw = ImageDraw.Draw(img)
    if border_frame:
        _draw_keepsake_scallop_stitch_border(
            draw, W, H, ss, m_outer, m_inner,
            mint=mint, lavender=lavender, cyan=cyan, cobalt=cobalt, snow=snow,
            footer_top_y=trim_y,
        )
        # Whimsical corner winter botanicals & starbursts in top-left & top-right corners
        _draw_corner_botanical_cluster(
            draw, m_inner, m_inner, +1, +1, scale=0.92 * ss,
            mint=mint, cyan=cyan, cobalt=cobalt, lavender=lavender, snow=snow,
        )
        _draw_corner_botanical_cluster(
            draw, W - m_inner, m_inner, -1, +1, scale=0.92 * ss,
            mint=mint, cyan=cyan, cobalt=cobalt, lavender=lavender, snow=snow,
        )

    band_bottom = H - pad_bottom
    band_height = 88 * ss
    band_center_y = band_bottom - band_height / 2.0

    if logo_img is not None:
        lx = pad_x
        ly = round(band_center_y - logo_img.height / 2.0)
        img.alpha_composite(logo_img, dest=(lx, ly))
        draw = ImageDraw.Draw(img)

        div_x = lx + logo_img.width + 22 * ss
        draw.line(
            [(div_x, band_center_y - 26 * ss), (div_x, band_center_y - 8 * ss)],
            fill=_with_alpha(lavender, 165),
            width=max(1, ss),
        )
        draw.line(
            [(div_x, band_center_y + 8 * ss), (div_x, band_center_y + 26 * ss)],
            fill=_with_alpha(lavender, 165),
            width=max(1, ss),
        )
        _draw_nostalgic_starburst(
            draw, div_x, band_center_y,
            r_vert=7.0 * ss, r_horiz=4.8 * ss, r_diag=2.8 * ss, r_waist=1.2 * ss,
            fill_main=_with_alpha(mint, 240),
        )

        avail_right_w = float((W - pad_x) - (div_x + 22 * ss))
        right_edge = float(W - pad_x)
        align_mode = "right"
    else:
        avail_right_w = float(W - 2 * pad_x - 40 * ss)
        right_edge = W / 2.0
        align_mode = "center"

    if (clean_title or clean_sub) and avail_right_w > 140:
        lead, tail = _split_editorial_title(clean_title)
        chosen_sz = 31 * ss
        fit_single_line = False
        for sz in range(33 * ss, 18 * ss - 1, -2 * ss):
            bf = _load_editorial_bold_serif(sz)
            itf = _load_nostalgic_italic_serif(round(sz * 1.03))
            tw, th, bw, iw = _measure_mixed_title(draw, lead, tail, bf, itf, gap_px=sz * 0.26)
            if tw <= avail_right_w:
                chosen_sz = sz
                fit_single_line = True
                break

        sub_sz = 18 * ss
        sub_h_est = (sub_sz * 1.15) if clean_sub else 0.0

        if fit_single_line or not (lead and tail):
            bf = _load_editorial_bold_serif(chosen_sz)
            itf = _load_nostalgic_italic_serif(round(chosen_sz * 1.03))
            gap_px = chosen_sz * 0.26
            tw, th, bw, _ = _measure_mixed_title(draw, lead, tail, bf, itf, gap_px=gap_px)
            total_h = th + ((9 * ss + sub_h_est) if clean_sub else 0.0)
            y_title = band_center_y - total_h / 2.0 - 3 * ss
            tx = (right_edge - tw) if align_mode == "right" else (right_edge - tw / 2.0)

            if lead:
                _draw_shadowed_text(draw, tx, y_title, lead, bf, snow, shadow_offset=3 * ss)
            if tail:
                _draw_shadowed_text(
                    draw,
                    tx + (bw + gap_px if lead else 0.0),
                    y_title,
                    tail,
                    itf,
                    _lerp_rgb(snow, lavender, 0.38, 255),
                    shadow_offset=3 * ss,
                )
            if tw + 28 * ss < avail_right_w:
                sp_x = (tx - 14 * ss) if align_mode == "right" else (tx + tw + 14 * ss)
                _draw_nostalgic_starburst(
                    draw, sp_x, y_title + th * 0.44,
                    r_vert=7.5 * ss, r_horiz=5.0 * ss, r_diag=2.6 * ss, r_waist=1.1 * ss,
                    fill_main=_with_alpha(mint, 240),
                )
            y_sub = y_title + th + 8 * ss
        else:
            # Ultra-long custom title fallback: stack lead above italic tail cleanly
            sz_stack = 22 * ss
            bf = _load_editorial_bold_serif(sz_stack)
            itf = _load_nostalgic_italic_serif(sz_stack)
            b_box = draw.textbbox((0, 0), lead, font=bf)
            i_box = draw.textbbox((0, 0), tail, font=itf)
            bw, bh = float(b_box[2] - b_box[0]), float(b_box[3] - b_box[1])
            iw, ih = float(i_box[2] - i_box[0]), float(i_box[3] - i_box[1])
            total_h = bh + 5 * ss + ih + ((6 * ss + sub_h_est) if clean_sub else 0.0)
            y0 = band_center_y - total_h / 2.0 - 2 * ss
            bx = (right_edge - bw) if align_mode == "right" else (right_edge - bw / 2.0)
            ix = (right_edge - iw) if align_mode == "right" else (right_edge - iw / 2.0)
            _draw_shadowed_text(draw, bx, y0, lead, bf, snow, shadow_offset=2 * ss)
            _draw_shadowed_text(draw, ix, y0 + bh + 5 * ss, tail, itf, _lerp_rgb(snow, lavender, 0.38, 255), shadow_offset=2 * ss)
            y_sub = y0 + bh + 5 * ss + ih + 6 * ss

        if clean_sub:
            _draw_date_or_subtitle(
                draw,
                right_or_center_x=right_edge,
                y_top=y_sub,
                subtitle=clean_sub,
                font_size=sub_sz,
                ss=ss,
                mint=mint,
                lavender=lavender,
                align=align_mode,
            )

    final_rgba = img.resize((width, height), Image.Resampling.LANCZOS)
    _atomic_save_png(final_rgba, dest_path)
    return dest_path


def _build_single_template_guide(width: int, height: int, dest_path: Path) -> Path:
    """Create a 300-DPI Photoshop/Canva bleed & safe-zone guide PNG."""
    is_landscape = width >= height
    trim_x = OVERSPRAY_LONG_PX if is_landscape else OVERSPRAY_SHORT_PX
    trim_y = OVERSPRAY_SHORT_PX if is_landscape else OVERSPRAY_LONG_PX
    safe_x = round(width * 0.035)
    safe_y = round(height * 0.035)

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    red_fill = (220, 38, 38, 115)
    draw.rectangle((0, 0, width - 1, trim_y - 1), fill=red_fill)
    draw.rectangle((0, height - trim_y, width - 1, height - 1), fill=red_fill)
    draw.rectangle((0, trim_y, trim_x - 1, height - trim_y - 1), fill=red_fill)
    draw.rectangle((width - trim_x, trim_y, width - 1, height - trim_y - 1), fill=red_fill)

    amber_fill = (245, 158, 11, 75)
    if safe_y > trim_y:
        draw.rectangle((trim_x, trim_y, width - trim_x - 1, safe_y - 1), fill=amber_fill)
        draw.rectangle((trim_x, height - safe_y, width - trim_x - 1, height - trim_y - 1), fill=amber_fill)
    if safe_x > trim_x:
        draw.rectangle((trim_x, safe_y, safe_x - 1, height - safe_y - 1), fill=amber_fill)
        draw.rectangle((width - safe_x, safe_y, width - trim_x - 1, height - safe_y - 1), fill=amber_fill)

    draw.rectangle((trim_x, trim_y, width - trim_x - 1, height - trim_y - 1), outline=(239, 68, 68, 240), width=2)
    draw.rectangle((safe_x, safe_y, width - safe_x - 1, height - safe_y - 1), outline=(16, 185, 129, 245), width=3)

    cx, cy = width // 2, height // 2
    draw.line([(cx - 35, cy), (cx + 35, cy)], fill=(16, 185, 129, 190), width=2)
    draw.line([(cx, cy - 35), (cx, cy + 35)], fill=(16, 185, 129, 190), width=2)

    orient_label = "LANDSCAPE (6x4 in)" if is_landscape else "PORTRAIT (4x6 in)"
    panel_w = min(width - 2 * safe_x - 32, 780)
    panel_x = safe_x + 16
    panel_y = safe_y + 16
    draw.rounded_rectangle(
        (panel_x, panel_y, panel_x + panel_w, panel_y + 132),
        radius=10,
        fill=(15, 23, 42, 215),
        outline=(16, 185, 129, 230),
        width=2,
    )

    h_font = _load_ui_sans(21)
    b_font = _load_ui_sans(16)
    lines = [
        (f"SELPHY CP1500 TEMPLATE GUIDE - {orient_label} {width}x{height} @ 300 DPI", (255, 255, 255, 255), h_font),
        (f"RED ZONE ({trim_x}px X / {trim_y}px Y): Cropped by borderless overspray (100x148mm RP-108)", (252, 165, 165, 255), b_font),
        (f"GREEN BOX ({safe_x}px X / {safe_y}px Y): Safe area for all logos, text & frames", (110, 231, 183, 255), b_font),
        ("Hide this guide layer and export custom overlay as 300 DPI Transparent RGBA PNG.", (203, 213, 225, 255), b_font),
    ]
    ly = panel_y + 14
    for txt, col, fnt in lines:
        draw.text((panel_x + 16, ly), txt, font=fnt, fill=col)
        ly += 28

    _atomic_save_png(img, dest_path)
    return dest_path


def generate_template_guides(output_dir: Optional[str | Path] = None) -> List[Path]:
    """Write 1800x1200 landscape and 1200x1800 portrait Photoshop/Canva bleed guides."""
    out_dir = Path(output_dir) if output_dir is not None else (PROJECT_ROOT / "assets")
    out_dir.mkdir(parents=True, exist_ok=True)
    g_land = _build_single_template_guide(
        1800, 1200, out_dir / "template_guide_landscape_1800x1200.png"
    )
    g_port = _build_single_template_guide(
        1200, 1800, out_dir / "template_guide_portrait_1200x1800.png"
    )
    return [g_land, g_port]


def _resolve_optional_file(raw_val: Any) -> Optional[Path]:
    s = str(raw_val or "").strip()
    if not s:
        return None
    p = Path(os.path.expanduser(os.path.expandvars(s)))
    return p if p.is_absolute() else (PROJECT_ROOT / p)


def _resolve_branding(
    active_cfg: Any,
    title: Optional[str],
    subtitle: Optional[str],
    logo_path: Optional[str | Path],
    logo_portrait_path: Optional[str | Path],
    logo_tint: Optional[str],
    text_color: Optional[str],
    subtitle_color: Optional[str],
    accent_color: Optional[str],
    secondary_accent_color: Optional[str],
    scrim_color: Optional[str],
    panel_color: Optional[str],
    bottom_scrim: Optional[bool],
    border_frame: Optional[bool],
) -> Dict[str, Any]:
    raw_b = getattr(active_cfg, "overlay_branding", None)
    if not isinstance(raw_b, dict):
        data_dict = getattr(active_cfg, "data", {})
        raw_b = data_dict.get("overlay_branding", {}) if isinstance(data_dict, dict) else {}

    merged = dict(DEFAULT_BRANDING)
    for k, v in raw_b.items():
        if v is not None:
            merged[k] = v

    if title is not None:
        merged["title"] = str(title)
    if subtitle is not None:
        merged["subtitle"] = str(subtitle)
    if logo_path is not None:
        merged["logo_path"] = str(logo_path)
        if logo_portrait_path is None:
            # Explicit single logo override applies to both orientations unless portrait also overridden
            merged["logo_portrait_path"] = str(logo_path)
    if logo_portrait_path is not None:
        merged["logo_portrait_path"] = str(logo_portrait_path)
    if logo_tint is not None:
        merged["logo_tint"] = str(logo_tint)
    if text_color is not None:
        merged["text_color"] = str(text_color)
    if subtitle_color is not None:
        merged["subtitle_color"] = str(subtitle_color)
    if accent_color is not None:
        merged["accent_color"] = str(accent_color)
    if secondary_accent_color is not None:
        merged["secondary_accent_color"] = str(secondary_accent_color)
    if scrim_color is not None:
        merged["scrim_color"] = str(scrim_color)
    if panel_color is not None:
        merged["panel_color"] = str(panel_color)
    if bottom_scrim is not None:
        merged["bottom_scrim"] = bool(bottom_scrim)
    if border_frame is not None:
        merged["border_frame"] = bool(border_frame)

    return merged


def generate_overlays(
    title: Optional[str] = None,
    subtitle: Optional[str] = None,
    logo_path: Optional[str | Path] = None,
    logo_portrait_path: Optional[str | Path] = None,
    logo_tint: Optional[str] = None,
    text_color: Optional[str] = None,
    subtitle_color: Optional[str] = None,
    accent_color: Optional[str] = None,
    secondary_accent_color: Optional[str] = None,
    scrim_color: Optional[str] = None,
    panel_color: Optional[str] = None,
    bottom_scrim: Optional[bool] = None,
    border_frame: Optional[bool] = None,
    template_guide: bool = False,
    cfg: Optional[Any] = None,
    output_dir: Optional[str | Path] = None,
    landscape_out: Optional[str | Path] = None,
    portrait_out: Optional[str | Path] = None,
) -> Dict[str, Any]:
    """Generate both landscape (1800x1200) and portrait (1200x1800) RGBA PNG overlays."""
    active_cfg = cfg if cfg is not None else default_config
    branding = _resolve_branding(
        active_cfg,
        title=title,
        subtitle=subtitle,
        logo_path=logo_path,
        logo_portrait_path=logo_portrait_path,
        logo_tint=logo_tint,
        text_color=text_color,
        subtitle_color=subtitle_color,
        accent_color=accent_color,
        secondary_accent_color=secondary_accent_color,
        scrim_color=scrim_color,
        panel_color=panel_color,
        bottom_scrim=bottom_scrim,
        border_frame=border_frame,
    )

    if output_dir is not None:
        base_out = Path(output_dir)
        land_dest = Path(landscape_out) if landscape_out else (base_out / "overlay.png")
        port_dest = Path(portrait_out) if portrait_out else (base_out / "overlay_portrait.png")
        guide_dir = base_out
    else:
        land_dest = (
            Path(landscape_out)
            if landscape_out
            else Path(getattr(active_cfg, "overlay_path", PROJECT_ROOT / "assets" / "overlay.png"))
        )
        port_dest = (
            Path(portrait_out)
            if portrait_out
            else Path(getattr(active_cfg, "overlay_portrait_path", PROJECT_ROOT / "assets" / "overlay_portrait.png"))
        )
        guide_dir = land_dest.parent

    if not land_dest.is_absolute():
        land_dest = PROJECT_ROOT / land_dest
    if not port_dest.is_absolute():
        port_dest = PROJECT_ROOT / port_dest

    resolved_land_logo = _resolve_optional_file(branding.get("logo_path"))
    resolved_port_logo = _resolve_optional_file(branding.get("logo_portrait_path")) or resolved_land_logo

    text_rgba = _parse_rgba(str(branding.get("text_color", "#FFFFFF")), (255, 255, 255, 255))
    subtitle_rgba = _parse_rgba(str(branding.get("subtitle_color", "#10D1B7")), (16, 209, 183, 255))
    accent_rgba = _parse_rgba(str(branding.get("accent_color", "#2097D0")), (32, 151, 208, 255))
    secondary_rgba = _parse_rgba(str(branding.get("secondary_accent_color", "#CCCCFF")), (204, 204, 255, 255))
    scrim_rgba = _parse_rgba(str(branding.get("scrim_color", "#00172E")), (0, 23, 46, 255))
    panel_rgba = _parse_rgba(str(branding.get("panel_color", "#02294B")), (2, 41, 75, 255))
    tint_val = str(branding.get("logo_tint", "#FFFFFF") or "")

    build_landscape_overlay(
        dest_path=land_dest,
        title=str(branding.get("title", "")),
        subtitle=str(branding.get("subtitle", "")),
        logo_path=resolved_land_logo,
        logo_tint=tint_val,
        text_rgba=text_rgba,
        subtitle_rgba=subtitle_rgba,
        accent_rgba=accent_rgba,
        secondary_rgba=secondary_rgba,
        scrim_rgba=scrim_rgba,
        panel_rgba=panel_rgba,
        bottom_scrim=bool(branding.get("bottom_scrim", True)),
        border_frame=bool(branding.get("border_frame", True)),
    )
    build_portrait_overlay(
        dest_path=port_dest,
        title=str(branding.get("title", "")),
        subtitle=str(branding.get("subtitle", "")),
        logo_path=resolved_port_logo,
        logo_tint=tint_val,
        text_rgba=text_rgba,
        subtitle_rgba=subtitle_rgba,
        accent_rgba=accent_rgba,
        secondary_rgba=secondary_rgba,
        scrim_rgba=scrim_rgba,
        panel_rgba=panel_rgba,
        bottom_scrim=bool(branding.get("bottom_scrim", True)),
        border_frame=bool(branding.get("border_frame", True)),
    )

    guides: List[Path] = []
    if template_guide:
        guides = generate_template_guides(guide_dir)

    land_logo_ok = bool(resolved_land_logo and resolved_land_logo.is_file())
    port_logo_ok = bool(resolved_port_logo and resolved_port_logo.is_file())

    return {
        "landscape_path": str(land_dest.resolve()),
        "portrait_path": str(port_dest.resolve()),
        "landscape_size": (1800, 1200),
        "portrait_size": (1200, 1800),
        "logo_used": land_logo_ok or port_logo_ok,
        "landscape_logo_used": land_logo_ok,
        "portrait_logo_used": port_logo_ok,
        "template_guides": [str(g.resolve()) for g in guides],
        "branding": branding,
    }


def _ascii_safe(val: Any) -> str:
    return str(val).encode("ascii", errors="replace").decode("ascii")


def main(argv: Optional[Sequence[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(
        description="Generate 300-DPI RGBA Landscape (1800x1200) and Portrait (1200x1800) print overlays."
    )
    parser.add_argument("--title", default=None, help="Event title text (pass '' to omit title).")
    parser.add_argument("--subtitle", default=None, help="Optional secondary line / date (e.g. 12.04.2026).")
    parser.add_argument("--logo", default=None, help="Path to landscape RGBA PNG logo.")
    parser.add_argument("--logo-portrait", default=None, help="Path to portrait RGBA PNG logo.")
    parser.add_argument("--logo-tint", default=None, help="Hex tint color for monochrome logo (e.g. #FFFFFF, or 'none').")
    parser.add_argument("--text-color", default=None, help="Hex color for title text (e.g. #FFFFFF).")
    parser.add_argument("--subtitle-color", default=None, help="Hex color for subtitle/date (e.g. #10D1B7).")
    parser.add_argument("--accent-color", default=None, help="Hex primary accent color (e.g. #2097D0).")
    parser.add_argument("--secondary-accent-color", default=None, help="Hex secondary accent color (e.g. #CCCCFF).")
    parser.add_argument("--no-scrim", action="store_true", help="Disable feathered velvet bottom scrim.")
    parser.add_argument("--no-border", action="store_true", help="Disable scalloped stitch border & corner botanicals.")
    parser.add_argument(
        "--template-guide",
        action="store_true",
        help="Also generate Photoshop/Canva bleed & safe-zone guide PNGs in assets/.",
    )
    parser.add_argument("--config", default=None, help="Path to config.json (defaults to repo config.json).")
    parser.add_argument("--out-dir", default=None, help="Optional output directory override.")
    args = parser.parse_args(argv)

    cfg_obj = Config(Path(args.config)) if args.config else default_config
    res = generate_overlays(
        title=args.title,
        subtitle=args.subtitle,
        logo_path=args.logo,
        logo_portrait_path=args.logo_portrait,
        logo_tint=args.logo_tint,
        text_color=args.text_color,
        subtitle_color=args.subtitle_color,
        accent_color=args.accent_color,
        secondary_accent_color=args.secondary_accent_color,
        bottom_scrim=False if args.no_scrim else None,
        border_frame=False if args.no_border else None,
        template_guide=bool(args.template_guide),
        cfg=cfg_obj,
        output_dir=args.out_dir,
    )

    print("Party Print Booth - Overlay Generator Complete")
    print(f"  Landscape (1800x1200) : {_ascii_safe(res['landscape_path'])} (logo={res['landscape_logo_used']})")
    print(f"  Portrait  (1200x1800) : {_ascii_safe(res['portrait_path'])} (logo={res['portrait_logo_used']})")
    print(
        f"  Branding              : title='{_ascii_safe(res['branding'].get('title', ''))}', "
        f"subtitle='{_ascii_safe(res['branding'].get('subtitle', ''))}'"
    )
    for g in res["template_guides"]:
        print(f"  Template Guide        : {_ascii_safe(g)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
