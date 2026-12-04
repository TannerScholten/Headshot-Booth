"""Generate commercial-prepress 300-DPI RGBA Anthropologie x Plaid Holiday keepsake overlays.

Engineered for Canon SELPHY CP1500 borderless 4"x6" / 6"x4" dye-sublimation printing
(1 pt = 4.167 px @ 300 DPI, RP-108 overspray ~47 px long edge / ~25 px short edge):
- Full-bleed grounded midnight-velvet footer (x = 0..W, y = trim_y..H) so zero raw photo
  slivers ever appear beneath the ribbon on Zenfolio gallery uploads or physical prints.
- Prepress safe zones baked directly into 1800x1200 & 1200x1800 canvases (bleed_shrink=0.0):
  3-sided scalloped bead-stitch portal border at m_outer=64 / m_inner=78 px, and all logos
  & typography strictly inside pad_x=104 px (0.35") and pad_bottom=62 px (0.21").
- Print-grade typography & minimum stroke weights (>= 2.5-3.0 px @ 300 DPI = 0.60-0.72 pt):
  Landscape 52px (12.5 pt) Palatino Bold+Italic title + 32px (7.7 pt) date + Logo-1-BW;
  Portrait  43px (10.3 pt) Palatino Bold+Italic title + 30px (7.2 pt) date + Logo-2-BW
  inside a compact <10% height footer so party outfits stay unobstructed.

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


# --- Vector Motifs: Starbursts, Winter Botanicals & Scalloped Keepsake Portal Border ---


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
        ang = i * (math.pi / 8.0) - (math.pi / 2.0)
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
        cr = r_waist * 1.4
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
    vein_width: int = 5,
) -> None:
    """Draw a pointed winter botanical leaf with print-grade >=2.5px center vein."""
    pts: List[Tuple[float, float]] = []
    ca, sa = math.cos(angle_rad), math.sin(angle_rad)
    pa, psa = -sa, ca
    steps = 10
    for side in (+1, -1):
        rng = range(steps + 1) if side == +1 else range(steps - 1, 0, -1)
        for k in rng:
            t = k / steps
            bulge = math.sin(t * math.pi) * (1.0 - 0.22 * t)
            along = t * length
            perp = side * half_width * bulge
            px = bx + ca * along + pa * perp
            py = by + sa * along + psa * perp
            pts.append((px, py))
    draw.polygon(pts, fill=fill)
    if vein_fill is not None:
        tx = bx + ca * (length * 0.76)
        ty = by + sa * (length * 0.76)
        draw.line([(bx, by), (tx, ty)], fill=vein_fill, width=max(5, int(vein_width)))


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
    ss: int,
    mint: Tuple[int, int, int, int],
    cyan: Tuple[int, int, int, int],
    cobalt: Tuple[int, int, int, int],
    lavender: Tuple[int, int, int, int],
    snow: Tuple[int, int, int, int],
) -> None:
    """Whimsical Anthropologie-style winter botanical sprig + snow-berries + starbursts."""
    w_stem_main = max(round(3.0 * ss), round(3.0 * scale))
    w_stem_sub = max(round(2.6 * ss), round(2.6 * scale))
    w_vein = max(round(2.5 * ss), 5)

    p0 = (cx + sx * 14 * scale, cy + sy * 14 * scale)
    p1_h = (cx + sx * 70 * scale, cy + sy * 6 * scale)
    p2_h = (cx + sx * 142 * scale, cy + sy * 21 * scale)
    h_pts = [_quad_bezier(p0, p1_h, p2_h, k / 18.0) for k in range(19)]
    draw.line(h_pts, fill=_with_alpha(mint, 235), width=w_stem_main)

    p1_v = (cx + sx * 6 * scale, cy + sy * 64 * scale)
    p2_v = (cx + sx * 19 * scale, cy + sy * 126 * scale)
    v_pts = [_quad_bezier(p0, p1_v, p2_v, k / 18.0) for k in range(19)]
    draw.line(v_pts, fill=_with_alpha(cyan, 228), width=w_stem_sub)

    vein = _with_alpha(snow, 175)
    for t_pos, side_sign, l_len, col in [
        (0.28, +1, 27 * scale, cyan),
        (0.46, -1, 25 * scale, mint),
        (0.64, +1, 24 * scale, mint),
        (0.82, -1, 20 * scale, cobalt),
        (0.98, 0, 22 * scale, mint),
    ]:
        bx, by = _quad_bezier(p0, p1_h, p2_h, t_pos)
        bx2, by2 = _quad_bezier(p0, p1_h, p2_h, min(1.0, t_pos + 0.04))
        tangent = math.atan2(by2 - by, bx2 - bx)
        ang = tangent + side_sign * sx * sy * 0.68
        _draw_leaf(draw, bx, by, ang, l_len, l_len * 0.29, _with_alpha(col, 232), vein, w_vein)

    for t_pos, side_sign, l_len, col in [
        (0.32, -1, 25 * scale, mint),
        (0.55, +1, 23 * scale, cyan),
        (0.78, -1, 20 * scale, cobalt),
        (0.98, 0, 20 * scale, cyan),
    ]:
        bx, by = _quad_bezier(p0, p1_v, p2_v, t_pos)
        bx2, by2 = _quad_bezier(p0, p1_v, p2_v, min(1.0, t_pos + 0.04))
        tangent = math.atan2(by2 - by, bx2 - bx)
        ang = tangent + side_sign * sx * sy * 0.68
        _draw_leaf(draw, bx, by, ang, l_len, l_len * 0.29, _with_alpha(col, 228), vein, w_vein)

    berry_offsets = [
        (12 * scale, 12 * scale, 6.2 * scale, lavender),
        (24 * scale, 9 * scale, 5.0 * scale, snow),
        (9 * scale, 24 * scale, 5.0 * scale, mint),
        (22 * scale, 22 * scale, 4.2 * scale, lavender),
    ]
    for ox, oy, br, bcol in berry_offsets:
        bcx = cx + sx * ox
        bcy = cy + sy * oy
        draw.ellipse((bcx - br, bcy - br, bcx + br, bcy + br), fill=_with_alpha(bcol, 248))
        hr = br * 0.34
        draw.ellipse(
            (bcx - br * 0.34 - hr, bcy - br * 0.34 - hr, bcx - br * 0.34 + hr, bcy - br * 0.34 + hr),
            fill=_with_alpha(snow, 252),
        )

    _draw_nostalgic_starburst(
        draw,
        cx + sx * 50 * scale,
        cy + sy * 46 * scale,
        r_vert=20 * scale,
        r_horiz=12.5 * scale,
        r_diag=7.0 * scale,
        r_waist=2.7 * scale,
        fill_main=_with_alpha(snow, 246),
        fill_core=_with_alpha(mint, 252),
    )
    _draw_nostalgic_starburst(
        draw,
        cx + sx * 106 * scale,
        cy + sy * 38 * scale,
        r_vert=12 * scale,
        r_horiz=8.0 * scale,
        r_diag=4.5 * scale,
        r_waist=1.9 * scale,
        fill_main=_with_alpha(lavender, 238),
    )
    _draw_nostalgic_starburst(
        draw,
        cx + sx * 38 * scale,
        cy + sy * 94 * scale,
        r_vert=11 * scale,
        r_horiz=7.5 * scale,
        r_diag=4.2 * scale,
        r_waist=1.8 * scale,
        fill_main=_with_alpha(mint, 235),
    )

    for dx, dy, dr, dcol in [
        (76 * scale, 29 * scale, 2.8 * scale, snow),
        (158 * scale, 19 * scale, 2.9 * scale, lavender),
        (29 * scale, 70 * scale, 2.6 * scale, snow),
        (70 * scale, 64 * scale, 2.4 * scale, cyan),
    ]:
        px, py = cx + sx * dx, cy + sy * dy
        draw.ellipse((px - dr, py - dr, px + dr, py + dr), fill=_with_alpha(dcol, 228))


def _draw_portal_arch_border(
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
    footer_top_y: Optional[int],
) -> None:
    """Draw prepress-thick (>=2.5-3.0 px @ 300 DPI) stitch border terminating cleanly at trim_y."""
    w_outer = round(3.0 * ss)   # 3.0 px @ 300 DPI = 0.72 pt
    w_inner = round(2.5 * ss)   # 2.5 px @ 300 DPI = 0.60 pt
    w_stitch = round(2.5 * ss)  # 2.5 px @ 300 DPI = 0.60 pt

    col_outer = _with_alpha(lavender, 224)
    col_inner = _with_alpha(cyan, 188)

    palette_cycle = [
        _with_alpha(mint, 240),
        _with_alpha(lavender, 240),
        _with_alpha(cyan, 236),
        _with_alpha(cobalt, 232),
    ]

    r_out = 16 * ss
    r_in = 12 * ss

    if footer_top_y is not None:
        # 3-sided portal frame grounded cleanly into the full-bleed velvet footer at footer_top_y
        # Outer portal: left vertical + top rounded corners + top horizontal + right vertical
        draw.line([(m_outer, footer_top_y), (m_outer, m_outer + r_out)], fill=col_outer, width=w_outer)
        draw.line([(W - m_outer, m_outer + r_out), (W - m_outer, footer_top_y)], fill=col_outer, width=w_outer)
        draw.line([(m_outer + r_out, m_outer), (W - m_outer - r_out, m_outer)], fill=col_outer, width=w_outer)
        draw.arc((m_outer, m_outer, m_outer + 2 * r_out, m_outer + 2 * r_out), start=180, end=270, fill=col_outer, width=w_outer)
        draw.arc((W - m_outer - 2 * r_out, m_outer, W - m_outer, m_outer + 2 * r_out), start=270, end=360, fill=col_outer, width=w_outer)

        # Inner portal
        draw.line([(m_inner, footer_top_y), (m_inner, m_inner + r_in)], fill=col_inner, width=w_inner)
        draw.line([(W - m_inner, m_inner + r_in), (W - m_inner, footer_top_y)], fill=col_inner, width=w_inner)
        draw.line([(m_inner + r_in, m_inner), (W - m_inner - r_in, m_inner)], fill=col_inner, width=w_inner)
        draw.arc((m_inner, m_inner, m_inner + 2 * r_in, m_inner + 2 * r_in), start=180, end=270, fill=col_inner, width=w_inner)
        draw.arc((W - m_inner - 2 * r_in, m_inner, W - m_inner, m_inner + 2 * r_in), start=270, end=360, fill=col_inner, width=w_inner)
    else:
        # Full 4-sided frame when bottom_scrim is disabled (--no-scrim)
        draw.rounded_rectangle((m_outer, m_outer, W - m_outer, H - m_outer), radius=r_out, outline=col_outer, width=w_outer)
        draw.rounded_rectangle((m_inner, m_inner, W - m_inner, H - m_inner), radius=r_in, outline=col_inner, width=w_inner)

    m_mid = (m_outer + m_inner) / 2.0
    step_px = 28 * ss
    corner_pad = 32 * ss

    # Top horizontal bead-stitch run (plus bottom run ONLY if --no-scrim)
    y_horiz_list = [m_mid] if footer_top_y is not None else [m_mid, H - m_mid]
    idx = 0
    x = float(m_outer + corner_pad)
    while x <= W - m_outer - corner_pad:
        col = palette_cycle[idx % len(palette_cycle)]
        for y_pos in y_horiz_list:
            if idx % 2 == 0:
                r = 3.1 * ss
                draw.ellipse((x - r, y_pos - r, x + r, y_pos + r), fill=col)
            else:
                rx, ry = 5.0 * ss, 3.0 * ss
                draw.polygon([(x, y_pos - ry), (x + rx, y_pos), (x, y_pos + ry), (x - rx, y_pos)], fill=col)
                draw.line([(x - 10 * ss, y_pos), (x - 6.5 * ss, y_pos)], fill=_with_alpha(snow, 180), width=w_stitch)
                draw.line([(x + 6.5 * ss, y_pos), (x + 10 * ss, y_pos)], fill=_with_alpha(snow, 180), width=w_stitch)
        x += step_px
        idx += 1

    # Left & Right vertical bead-stitch runs stopping cleanly above footer_top_y
    y = float(m_outer + corner_pad)
    y_stop = (footer_top_y - 16 * ss) if footer_top_y is not None else (H - m_outer - corner_pad)
    while y <= y_stop:
        col = palette_cycle[idx % len(palette_cycle)]
        for x_pos in (m_mid, W - m_mid):
            if idx % 2 == 0:
                r = 3.1 * ss
                draw.ellipse((x_pos - r, y - r, x_pos + r, y + r), fill=col)
            else:
                rx, ry = 3.0 * ss, 5.0 * ss
                draw.polygon([(x_pos, y - ry), (x_pos + rx, y), (x_pos, y + ry), (x_pos - rx, y)], fill=col)
                draw.line([(x_pos, y - 10 * ss), (x_pos, y - 6.5 * ss)], fill=_with_alpha(snow, 180), width=w_stitch)
                draw.line([(x_pos, y + 6.5 * ss), (x_pos, y + 10 * ss)], fill=_with_alpha(snow, 180), width=w_stitch)
        y += step_px
        idx += 1


def _draw_full_bleed_grounded_footer(
    base_img: Image.Image,
    ss: int,
    footer_height_px: int,
    scrim_rgba: Tuple[int, int, int, int],
    panel_rgba: Tuple[int, int, int, int],
    mint: Tuple[int, int, int, int],
    lavender: Tuple[int, int, int, int],
    cyan: Tuple[int, int, int, int],
    cobalt: Tuple[int, int, int, int],
    snow: Tuple[int, int, int, int],
) -> int:
    """Render full-bleed grounded #02294B -> #00172E velvet footer (x=0..W, y=trim_y..H)."""
    W, H = base_img.size
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(layer)

    trim_y = H - footer_height_px

    # 1. Subtle 18px ambient transition shadow right above trim_y (zero haze over outfits!)
    glow_h = 18 * ss
    for gy in range(trim_y - glow_h, trim_y):
        gt = (gy - (trim_y - glow_h)) / max(1, glow_h)
        g_alpha = round(48 * (gt * gt))
        if g_alpha > 0:
            sdraw.line([(0, gy), (W - 1, gy)], fill=_with_alpha(scrim_rgba, g_alpha), width=1)

    # 2. Full-bleed edge-to-edge velvet band (x = 0 .. W-1, y = trim_y .. H-1, alpha 228..248)
    band_span = max(1, (H - 1) - trim_y)
    for y in range(trim_y, H):
        bt = (y - trim_y) / band_span
        alpha = round(228 + 20 * bt)  # 228 at trim_y -> 248 at y = H - 1
        col = _lerp_rgb(panel_rgba, scrim_rgba, bt, alpha)
        sdraw.line([(0, y), (W - 1, y)], fill=col, width=1)

    # 3. Print-grade (>=2.5-3.0 px @ 300 DPI) multi-color scalloped ric-rac trim across full width
    w_rule = round(2.8 * ss)
    w_sub_rule = round(2.5 * ss)
    w_scallop = round(2.6 * ss)

    sdraw.line([(0, trim_y), (W - 1, trim_y)], fill=_with_alpha(lavender, 215), width=w_rule)
    sdraw.line([(0, trim_y + 5 * ss), (W - 1, trim_y + 5 * ss)], fill=_with_alpha(cyan, 125), width=w_sub_rule)

    cycle = [
        _with_alpha(mint, 248),
        _with_alpha(lavender, 248),
        _with_alpha(cyan, 244),
        _with_alpha(cobalt, 240),
    ]
    scallop_w = 28 * ss
    sc_idx = 0
    sx = 0.0
    while sx < W:
        col = cycle[sc_idx % len(cycle)]
        arc_box = (sx, trim_y - 7.5 * ss, sx + scallop_w, trim_y + 7.5 * ss)
        sdraw.arc(arc_box, start=190, end=350, fill=col, width=w_scallop)
        mid_x = sx + scallop_w / 2.0
        dr = 2.6 * ss
        dot_col = _with_alpha(snow, 242) if sc_idx % 2 == 0 else col
        sdraw.ellipse((mid_x - dr, trim_y - 10.0 * ss - dr, mid_x + dr, trim_y - 10.0 * ss + dr), fill=dot_col)
        sx += scallop_w
        sc_idx += 1

    composited = Image.alpha_composite(base_img, layer)
    base_img.paste(composited, (0, 0))
    return trim_y


# --- Prepress Ink-Bound Editorial Serif + Italic Typography ---


def _split_editorial_title(title: str) -> Tuple[str, str]:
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
    sh_alpha = min(210, round(fill[3] * 0.82))
    draw.text((x + shadow_offset, y + shadow_offset), text, font=font, fill=(0, 10, 22, sh_alpha))
    draw.text((x, y), text, font=font, fill=fill)


def _measure_mixed_title_ink(
    draw: ImageDraw.ImageDraw,
    lead: str,
    italic_tail: str,
    bold_font: Any,
    italic_font: Any,
    gap_px: float,
) -> Tuple[float, float, float, float, float]:
    """Return (total_w, ink_top, ink_bottom, lead_advance_x, lead_left_bearing)."""
    tops: List[float] = []
    bottoms: List[float] = []
    lead_w = 0.0
    lead_x0 = 0.0

    if lead:
        bb = draw.textbbox((0, 0), lead, font=bold_font)
        lead_x0 = float(bb[0])
        lead_w = float(bb[2] - bb[0])
        tops.append(float(bb[1]))
        bottoms.append(float(bb[3]))

    tail_w = 0.0
    if italic_tail:
        ib = draw.textbbox((0, 0), italic_tail, font=italic_font)
        tail_w = float(ib[2] - ib[0])
        tops.append(float(ib[1]))
        bottoms.append(float(ib[3]))

    if not tops:
        return (0.0, 0.0, 0.0, 0.0, 0.0)

    total_w = lead_w + (gap_px if (lead and italic_tail) else 0.0) + tail_w
    return (total_w, min(tops), max(bottoms), lead_w, lead_x0)


def _measure_and_draw_date_or_subtitle(
    draw: ImageDraw.ImageDraw,
    anchor_x: float,
    ink_top_target_y: float,
    subtitle: str,
    font_size: int,
    ss: int,
    mint: Tuple[int, int, int, int],
    lavender: Tuple[int, int, int, int],
    align: str = "right",
    measure_only: bool = False,
) -> Tuple[float, float]:
    """Measure/render '12 . 04 . 2026' or custom subtitle aligned to exact ink_top_target_y."""
    clean = (subtitle or "").strip()
    if not clean:
        return (0.0, 0.0)

    font = _load_editorial_bold_serif(font_size)
    m = _DATE_DOT_RE.match(clean)
    if m:
        tokens = [m.group(1), m.group(2), m.group(3)]
        sep_w = round(font_size * 0.85)
        boxes = [draw.textbbox((0, 0), tok, font=font) for tok in tokens]
        widths = [float(b[2] - b[0]) for b in boxes]
        ink_top = min(float(b[1]) for b in boxes)
        ink_bot = max(float(b[3]) for b in boxes)
        ink_h = ink_bot - ink_top
        total_w = sum(widths) + sep_w * (len(tokens) - 1)

        if not measure_only:
            start_x = (anchor_x - total_w) if align == "right" else (anchor_x - total_w / 2.0)
            draw_y = ink_top_target_y - ink_top
            cx = start_x
            for idx, tok in enumerate(tokens):
                bx0 = float(boxes[idx][0])
                _draw_shadowed_text(draw, cx - bx0, draw_y, tok, font, mint, shadow_offset=2 * ss)
                cx += widths[idx]
                if idx < len(tokens) - 1:
                    dot_x = cx + sep_w / 2.0
                    dot_y = ink_top_target_y + ink_h * 0.52
                    dr = max(4.2 * ss, font_size * 0.14)
                    draw.polygon(
                        [(dot_x, dot_y - dr), (dot_x + dr, dot_y), (dot_x, dot_y + dr), (dot_x - dr, dot_y)],
                        fill=lavender,
                    )
                    cx += sep_w
        return (total_w, ink_h)

    tracking = round(font_size * 0.08, 2)
    boxes_c = [draw.textbbox((0, 0), ch, font=font) for ch in clean]
    advs = [
        (draw.textlength(ch, font=font) if hasattr(draw, "textlength") else float(b[2] - b[0]))
        for ch, b in zip(clean, boxes_c)
    ]
    ink_top = min(float(b[1]) for b in boxes_c)
    ink_bot = max(float(b[3]) for b in boxes_c)
    ink_h = ink_bot - ink_top
    total_w = sum(advs) + tracking * max(0, len(clean) - 1)

    if not measure_only:
        start_x = (anchor_x - total_w) if align == "right" else (anchor_x - total_w / 2.0)
        draw_y = ink_top_target_y - ink_top
        cx = start_x
        for idx, ch in enumerate(clean):
            _draw_shadowed_text(draw, cx, draw_y, ch, font, mint, shadow_offset=2 * ss)
            cx += advs[idx] + tracking
    return (total_w, ink_h)


def _render_footer_lockup(
    img: Image.Image,
    ss: int,
    W: int,
    H: int,
    trim_y: int,
    pad_x: int,
    pad_bottom: int,
    logo_img: Optional[Image.Image],
    title: str,
    subtitle: str,
    target_title_px_1x: int,
    target_date_px_1x: int,
    snow: Tuple[int, int, int, int],
    lavender: Tuple[int, int, int, int],
    mint: Tuple[int, int, int, int],
) -> None:
    """Place logo + mixed serif/italic title + date strictly inside [pad_x..W-pad_x] & >=pad_bottom."""
    safe_top_y = float(trim_y + 14 * ss)
    safe_bottom_y = float(H - pad_bottom)
    corridor_mid_y = (safe_top_y + safe_bottom_y) / 2.0
    w_div = round(2.6 * ss)  # >= 2.5px @ 300 DPI minimum stroke thickness

    draw = ImageDraw.Draw(img)

    if logo_img is not None:
        lx = pad_x
        ly = round(corridor_mid_y - logo_img.height / 2.0)
        # Strictly clamp inside [trim_y + 8*ss .. H - pad_bottom]
        ly = min(ly, int(safe_bottom_y) - logo_img.height)
        ly = max(ly, trim_y + 8 * ss)
        img.alpha_composite(logo_img, dest=(lx, ly))
        draw = ImageDraw.Draw(img)

        div_x = lx + logo_img.width + 24 * ss
        draw.line(
            [(div_x, corridor_mid_y - 34 * ss), (div_x, corridor_mid_y - 11 * ss)],
            fill=_with_alpha(lavender, 195),
            width=w_div,
        )
        draw.line(
            [(div_x, corridor_mid_y + 11 * ss), (div_x, corridor_mid_y + 34 * ss)],
            fill=_with_alpha(lavender, 195),
            width=w_div,
        )
        _draw_nostalgic_starburst(
            draw,
            div_x,
            corridor_mid_y,
            r_vert=8.5 * ss,
            r_horiz=5.6 * ss,
            r_diag=3.2 * ss,
            r_waist=1.5 * ss,
            fill_main=_with_alpha(mint, 245),
        )
        avail_w = float((W - pad_x) - (div_x + 24 * ss))
        anchor_x = float(W - pad_x)
        align_mode = "right"
    else:
        avail_w = float(W - 2 * pad_x)
        anchor_x = W / 2.0
        align_mode = "center"

    clean_title = (title or "").strip()
    clean_sub = (subtitle or "").strip()
    if (not clean_title and not clean_sub) or avail_w <= 120:
        return

    lead, tail = _split_editorial_title(clean_title)
    preferred_title_sz = target_title_px_1x * ss
    min_title_sz = 22 * ss
    chosen_sz = min_title_sz
    fit_single = False

    for sz in range(preferred_title_sz, min_title_sz - 1, -2 * ss):
        bf = _load_editorial_bold_serif(sz)
        itf = _load_nostalgic_italic_serif(round(sz * 1.02))
        tw, _, _, _, _ = _measure_mixed_title_ink(draw, lead, tail, bf, itf, gap_px=sz * 0.26)
        if tw <= avail_w:
            chosen_sz = sz
            fit_single = True
            break

    date_sz = target_date_px_1x * ss
    # Ensure custom very long subtitles also never exceed avail_w
    while date_sz > 18 * ss and clean_sub:
        sw, _ = _measure_and_draw_date_or_subtitle(
            draw, anchor_x, 0.0, clean_sub, date_sz, ss, mint, lavender, align=align_mode, measure_only=True
        )
        if sw <= avail_w:
            break
        date_sz -= 2 * ss

    _, sub_ink_h = _measure_and_draw_date_or_subtitle(
        draw, anchor_x, 0.0, clean_sub, date_sz, ss, mint, lavender, align=align_mode, measure_only=True
    )

    if fit_single or not (lead and tail):
        bf = _load_editorial_bold_serif(chosen_sz)
        itf = _load_nostalgic_italic_serif(round(chosen_sz * 1.02))
        gap_px = chosen_sz * 0.26
        tw, t_ink_top, t_ink_bot, lead_w, lead_x0 = _measure_mixed_title_ink(
            draw, lead, tail, bf, itf, gap_px=gap_px
        )
        t_ink_h = t_ink_bot - t_ink_top
        line_gap = (12 * ss) if (clean_title and clean_sub) else 0.0
        total_ink_h = t_ink_h + line_gap + sub_ink_h

        block_top = corridor_mid_y - total_ink_h / 2.0
        # Clamp strictly so bottom ink never crosses safe_bottom_y (H - pad_bottom)!
        if block_top + total_ink_h > safe_bottom_y:
            block_top = safe_bottom_y - total_ink_h
        if block_top < safe_top_y:
            block_top = safe_top_y

        if clean_title:
            start_x = (anchor_x - tw) if align_mode == "right" else (anchor_x - tw / 2.0)
            draw_y = block_top - t_ink_top
            if lead:
                _draw_shadowed_text(draw, start_x - lead_x0, draw_y, lead, bf, snow, shadow_offset=3 * ss)
            if tail:
                ib = draw.textbbox((0, 0), tail, font=itf)
                tx_tail = start_x + (lead_w + gap_px if lead else 0.0) - float(ib[0])
                _draw_shadowed_text(
                    draw,
                    tx_tail,
                    draw_y,
                    tail,
                    itf,
                    _lerp_rgb(snow, lavender, 0.40, 255),
                    shadow_offset=3 * ss,
                )

            if tw + 34 * ss < avail_w:
                sp_x = (start_x - 18 * ss) if align_mode == "right" else (start_x + tw + 18 * ss)
                _draw_nostalgic_starburst(
                    draw,
                    sp_x,
                    block_top + t_ink_h * 0.48,
                    r_vert=9.5 * ss,
                    r_horiz=6.2 * ss,
                    r_diag=3.4 * ss,
                    r_waist=1.4 * ss,
                    fill_main=_with_alpha(mint, 245),
                )

        if clean_sub:
            sub_ink_top_y = block_top + (t_ink_h + line_gap if clean_title else 0.0)
            _measure_and_draw_date_or_subtitle(
                draw,
                anchor_x=anchor_x,
                ink_top_target_y=sub_ink_top_y,
                subtitle=clean_sub,
                font_size=date_sz,
                ss=ss,
                mint=mint,
                lavender=lavender,
                align=align_mode,
                measure_only=False,
            )
    else:
        # Two-line stacked fallback for ultra-long custom titles on narrow portrait canvas
        sz_stack = 26 * ss
        bf = _load_editorial_bold_serif(sz_stack)
        itf = _load_nostalgic_italic_serif(sz_stack)
        bb = draw.textbbox((0, 0), lead, font=bf)
        ib = draw.textbbox((0, 0), tail, font=itf)
        bh = float(bb[3] - bb[1])
        ih = float(ib[3] - ib[1])
        sub_gap = (8 * ss) if clean_sub else 0.0
        total_h = bh + 6 * ss + ih + sub_gap + sub_ink_h
        y0 = max(safe_top_y - 4 * ss, min(safe_bottom_y - total_h, corridor_mid_y - total_h / 2.0))

        bw = float(bb[2] - bb[0])
        iw = float(ib[2] - ib[0])
        bx = (anchor_x - bw) if align_mode == "right" else (anchor_x - bw / 2.0)
        ix = (anchor_x - iw) if align_mode == "right" else (anchor_x - iw / 2.0)
        _draw_shadowed_text(draw, bx - float(bb[0]), y0 - float(bb[1]), lead, bf, snow, shadow_offset=2 * ss)
        y1 = y0 + bh + 6 * ss
        _draw_shadowed_text(
            draw, ix - float(ib[0]), y1 - float(ib[1]), tail, itf, _lerp_rgb(snow, lavender, 0.40, 255), shadow_offset=2 * ss
        )
        if clean_sub:
            _measure_and_draw_date_or_subtitle(
                draw,
                anchor_x=anchor_x,
                ink_top_target_y=y1 + ih + sub_gap,
                subtitle=clean_sub,
                font_size=min(date_sz, 24 * ss),
                ss=ss,
                mint=mint,
                lavender=lavender,
                align=align_mode,
                measure_only=False,
            )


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
    """Render 1800x1200 prepress-grade Anthropologie x Plaid holiday keepsake overlay."""
    width, height = 1800, 1200
    ss = 2
    W, H = width * ss, height * ss
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    cobalt = (11, 123, 188, 255)
    cyan = accent_rgba
    mint = subtitle_rgba
    lavender = secondary_rgba
    snow = text_rgba

    m_outer = 64 * ss
    m_inner = 78 * ss
    pad_x = 104 * ss
    pad_bottom = 62 * ss
    footer_h = 176 * ss

    clean_title = (title or "").strip()
    clean_sub = (subtitle or "").strip()
    logo_img = trim_and_tint_logo(logo_path, max_w=276 * ss, max_h=96 * ss, tint_color=logo_tint)
    has_footer = bool(clean_title or clean_sub or logo_img is not None)

    trim_y: Optional[int] = None
    if bottom_scrim and has_footer:
        trim_y = _draw_full_bleed_grounded_footer(
            img,
            ss=ss,
            footer_height_px=footer_h,
            scrim_rgba=scrim_rgba,
            panel_rgba=panel_rgba,
            mint=mint,
            lavender=lavender,
            cyan=cyan,
            cobalt=cobalt,
            snow=snow,
        )

    draw = ImageDraw.Draw(img)
    if border_frame:
        _draw_portal_arch_border(
            draw, W, H, ss, m_outer, m_inner,
            mint=mint, lavender=lavender, cyan=cyan, cobalt=cobalt, snow=snow,
            footer_top_y=trim_y,
        )
        _draw_corner_botanical_cluster(
            draw, m_inner, m_inner, +1, +1, scale=1.0 * ss, ss=ss,
            mint=mint, cyan=cyan, cobalt=cobalt, lavender=lavender, snow=snow,
        )
        _draw_corner_botanical_cluster(
            draw, W - m_inner, m_inner, -1, +1, scale=1.0 * ss, ss=ss,
            mint=mint, cyan=cyan, cobalt=cobalt, lavender=lavender, snow=snow,
        )

    effective_trim_y = trim_y if trim_y is not None else (H - footer_h)
    _render_footer_lockup(
        img=img,
        ss=ss,
        W=W,
        H=H,
        trim_y=effective_trim_y,
        pad_x=pad_x,
        pad_bottom=pad_bottom,
        logo_img=logo_img,
        title=clean_title,
        subtitle=clean_sub,
        target_title_px_1x=52,   # 52 px @ 300 DPI = 12.5 pt
        target_date_px_1x=32,    # 32 px @ 300 DPI = 7.7 pt
        snow=snow,
        lavender=lavender,
        mint=mint,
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
    """Render 1200x1800 prepress-grade Anthropologie x Plaid portrait holiday keepsake overlay."""
    width, height = 1200, 1800
    ss = 2
    W, H = width * ss, height * ss
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    cobalt = (11, 123, 188, 255)
    cyan = accent_rgba
    mint = subtitle_rgba
    lavender = secondary_rgba
    snow = text_rgba

    m_outer = 64 * ss
    m_inner = 78 * ss
    pad_x = 104 * ss
    pad_bottom = 62 * ss
    footer_h = 176 * ss  # 176 / 1800 = 9.78% (< 10% height!)

    clean_title = (title or "").strip()
    clean_sub = (subtitle or "").strip()
    logo_img = trim_and_tint_logo(logo_path, max_w=144 * ss, max_h=102 * ss, tint_color=logo_tint)
    has_footer = bool(clean_title or clean_sub or logo_img is not None)

    trim_y: Optional[int] = None
    if bottom_scrim and has_footer:
        trim_y = _draw_full_bleed_grounded_footer(
            img,
            ss=ss,
            footer_height_px=footer_h,
            scrim_rgba=scrim_rgba,
            panel_rgba=panel_rgba,
            mint=mint,
            lavender=lavender,
            cyan=cyan,
            cobalt=cobalt,
            snow=snow,
        )

    draw = ImageDraw.Draw(img)
    if border_frame:
        _draw_portal_arch_border(
            draw, W, H, ss, m_outer, m_inner,
            mint=mint, lavender=lavender, cyan=cyan, cobalt=cobalt, snow=snow,
            footer_top_y=trim_y,
        )
        _draw_corner_botanical_cluster(
            draw, m_inner, m_inner, +1, +1, scale=0.92 * ss, ss=ss,
            mint=mint, cyan=cyan, cobalt=cobalt, lavender=lavender, snow=snow,
        )
        _draw_corner_botanical_cluster(
            draw, W - m_inner, m_inner, -1, +1, scale=0.92 * ss, ss=ss,
            mint=mint, cyan=cyan, cobalt=cobalt, lavender=lavender, snow=snow,
        )

    effective_trim_y = trim_y if trim_y is not None else (H - footer_h)
    _render_footer_lockup(
        img=img,
        ss=ss,
        W=W,
        H=H,
        trim_y=effective_trim_y,
        pad_x=pad_x,
        pad_bottom=pad_bottom,
        logo_img=logo_img,
        title=clean_title,
        subtitle=clean_sub,
        target_title_px_1x=43,   # 43 px @ 300 DPI = 10.3 pt
        target_date_px_1x=30,    # 30 px @ 300 DPI = 7.2 pt
        snow=snow,
        lavender=lavender,
        mint=mint,
    )

    final_rgba = img.resize((width, height), Image.Resampling.LANCZOS)
    _atomic_save_png(final_rgba, dest_path)
    return dest_path


def _build_single_template_guide(width: int, height: int, dest_path: Path) -> Path:
    """Create a 300-DPI Photoshop/Canva bleed & commercial safe-zone guide PNG."""
    is_landscape = width >= height
    trim_x = OVERSPRAY_LONG_PX if is_landscape else OVERSPRAY_SHORT_PX
    trim_y = OVERSPRAY_SHORT_PX if is_landscape else OVERSPRAY_LONG_PX
    safe_x = 96
    safe_y = 64 if is_landscape else 84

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

    draw.rectangle((trim_x, trim_y, width - trim_x - 1, height - trim_y - 1), outline=(239, 68, 68, 240), width=3)
    draw.rectangle((safe_x, safe_y, width - safe_x - 1, height - safe_y - 1), outline=(16, 185, 129, 245), width=3)

    cx, cy = width // 2, height // 2
    draw.line([(cx - 35, cy), (cx + 35, cy)], fill=(16, 185, 129, 190), width=3)
    draw.line([(cx, cy - 35), (cx, cy + 35)], fill=(16, 185, 129, 190), width=3)

    orient_label = "LANDSCAPE (6x4 in)" if is_landscape else "PORTRAIT (4x6 in)"
    panel_w = min(width - 2 * safe_x - 32, 860)
    panel_x = safe_x + 16
    panel_y = safe_y + 16
    draw.rounded_rectangle(
        (panel_x, panel_y, panel_x + panel_w, panel_y + 132),
        radius=10,
        fill=(15, 23, 42, 215),
        outline=(16, 185, 129, 230),
        width=3,
    )

    h_font = _load_ui_sans(21)
    b_font = _load_ui_sans(16)
    lines = [
        (f"SELPHY CP1500 TEMPLATE GUIDE - {orient_label} {width}x{height} @ 300 DPI", (255, 255, 255, 255), h_font),
        (f"RED ZONE ({trim_x}px X / {trim_y}px Y): Cropped by borderless overspray (100x148mm RP-108)", (252, 165, 165, 255), b_font),
        (f"GREEN BOX ({safe_x}px X / {safe_y}px Y): Safe area for all logos & text", (110, 231, 183, 255), b_font),
        ("Keep center photo window transparent; export custom overlay as 300 DPI RGBA PNG.", (203, 213, 225, 255), b_font),
    ]
    ly = panel_y + 14
    for txt, col, fnt in lines:
        draw.text((panel_x + 16, ly), txt, font=fnt, fill=col)
        ly += 28

    _atomic_save_png(img, dest_path)
    return dest_path


def _atomic_write_text(dest_path: Path, text: str) -> None:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest_path.parent / f".{dest_path.name}.tmp.{os.getpid()}.txt"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, dest_path)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def _build_starter_svg(width: int, height: int) -> str:
    """Build Figma & Canva editable SVG starter template with removable guide layer."""
    is_landscape = width >= height
    trim_x = OVERSPRAY_LONG_PX if is_landscape else OVERSPRAY_SHORT_PX
    trim_y = OVERSPRAY_SHORT_PX if is_landscape else OVERSPRAY_LONG_PX
    safe_x = 96
    safe_y = 64 if is_landscape else 84
    footer_y = height - 176
    orient_title = "HORIZONTAL 6x4 in (1800x1200)" if is_landscape else "VERTICAL 4x6 in (1200x1800)"

    title_size = 50 if is_landscape else 42
    date_size = 30 if is_landscape else 28
    title_y = footer_y + 70
    date_y = footer_y + 106
    text_right_x = width - 104
    logo_x = 104
    logo_y = footer_y + 44

    cx = width // 2
    cy = round(footer_y * 0.48)
    card_w = min(width - 2 * safe_x - 80, 760)
    card_x = cx - card_w // 2
    card_y = cy - 78

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
  <defs>
    <linearGradient id="plaidFooterGrad" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#02294B" stop-opacity="0.93" />
      <stop offset="100%" stop-color="#00172E" stop-opacity="0.97" />
    </linearGradient>
  </defs>

  <!-- LAYER 1: EDITABLE BRAND FRAME (Customize freely; keep center photo area empty/transparent!) -->
  <g id="Sample_Brand_Frame_Editable">
    <!-- 3-sided decorative inner border meeting the grounded footer -->
    <path d="M 64 {footer_y} L 64 80 Q 64 64 80 64 L {width - 80} 64 Q {width - 64} 64 {width - 64} 80 L {width - 64} {footer_y}"
          fill="none" stroke="#CCCCFF" stroke-width="3" stroke-opacity="0.88" />
    <path d="M 78 {footer_y} L 78 90 Q 78 78 90 78 L {width - 90} 78 Q {width - 78} 78 {width - 78} 90 L {width - 78} {footer_y}"
          fill="none" stroke="#2097D0" stroke-width="2.5" stroke-opacity="0.72" />

    <!-- Grounded full-bleed bottom footer (extends to y={height} so no raw sliver appears) -->
    <rect x="0" y="{footer_y}" width="{width}" height="176" fill="url(#plaidFooterGrad)" />
    <line x1="0" y1="{footer_y}" x2="{width}" y2="{footer_y}" stroke="#CCCCFF" stroke-width="3" />
    <line x1="0" y1="{footer_y + 5}" x2="{width}" y2="{footer_y + 5}" stroke="#10D1B7" stroke-width="2.5" stroke-opacity="0.75" />

    <!-- Replaceable left logo placeholder (swap with white Plaid logo SVG/PNG inside green safe box) -->
    <g id="Brand_Logo_Area">
      <rect x="{logo_x}" y="{logo_y}" width="196" height="68" rx="8" fill="none" stroke="#CCCCFF" stroke-width="2" stroke-dasharray="6,5" stroke-opacity="0.65" />
      <text x="{logo_x + 98}" y="{logo_y + 42}" fill="#FFFFFF" font-family="Georgia, 'Palatino Linotype', serif" font-size="26" font-weight="bold" text-anchor="middle" letter-spacing="3">PLAID</text>
    </g>

    <!-- Editable event title & date (kept strictly inside safe margins) -->
    <text x="{text_right_x}" y="{title_y}" fill="#FFFFFF" font-family="'Palatino Linotype', Georgia, serif" font-size="{title_size}" font-weight="bold" text-anchor="end">Plaid Holiday Party</text>
    <text x="{text_right_x}" y="{date_y}" fill="#10D1B7" font-family="'Palatino Linotype', Georgia, serif" font-size="{date_size}" font-weight="bold" text-anchor="end" letter-spacing="2">12.04.2026</text>
  </g>

  <!-- LAYER 2: SAFE-ZONE GUIDES (HIDE OR DELETE THIS ENTIRE GROUP BEFORE EXPORTING PNG!) -->
  <g id="DELETE_BEFORE_EXPORT_SafeZone_Guides">
    <!-- Red borderless overspray trim zone ({trim_x}px X / {trim_y}px Y) -->
    <rect x="0" y="0" width="{width}" height="{trim_y}" fill="#DC2626" fill-opacity="0.34" />
    <rect x="0" y="{height - trim_y}" width="{width}" height="{trim_y}" fill="#DC2626" fill-opacity="0.34" />
    <rect x="0" y="{trim_y}" width="{trim_x}" height="{height - 2 * trim_y}" fill="#DC2626" fill-opacity="0.34" />
    <rect x="{width - trim_x}" y="{trim_y}" width="{trim_x}" height="{height - 2 * trim_y}" fill="#DC2626" fill-opacity="0.34" />
    <rect x="{trim_x}" y="{trim_y}" width="{width - 2 * trim_x}" height="{height - 2 * trim_y}" fill="none" stroke="#EF4444" stroke-width="2.5" />

    <!-- Green commercial safe zone ({safe_x}px X / {safe_y}px Y) -->
    <rect x="{safe_x}" y="{safe_y}" width="{width - 2 * safe_x}" height="{height - 2 * safe_y}" fill="none" stroke="#10B981" stroke-width="3" stroke-dasharray="14,8" />

    <!-- Center reminder callout -->
    <rect x="{card_x}" y="{card_y}" width="{card_w}" height="156" rx="12" fill="#0F172A" fill-opacity="0.86" stroke="#10B981" stroke-width="2.5" />
    <text x="{cx}" y="{card_y + 38}" fill="#FFFFFF" font-family="Segoe UI, Arial, sans-serif" font-size="21" font-weight="bold" text-anchor="middle">STARTER TEMPLATE - {orient_title}</text>
    <text x="{cx}" y="{card_y + 70}" fill="#FCA5A5" font-family="Segoe UI, Arial, sans-serif" font-size="16" text-anchor="middle">RED OUTER RIM ({trim_x}px X / {trim_y}px Y) = Trimmed off by Canon SELPHY borderless overspray</text>
    <text x="{cx}" y="{card_y + 98}" fill="#6EE7B7" font-family="Segoe UI, Arial, sans-serif" font-size="16" text-anchor="middle">GREEN DASHED BOX ({safe_x}px X / {safe_y}px Y) = Keep ALL logos &amp; text inside this box</text>
    <text x="{cx}" y="{card_y + 130}" fill="#FDE68A" font-family="Segoe UI, Arial, sans-serif" font-size="16" font-weight="bold" text-anchor="middle">KEEP CENTER TRANSPARENT &amp; DELETE THIS GUIDE GROUP BEFORE PNG EXPORT!</text>
  </g>
</svg>
"""


def _build_client_overlay_specs_markdown() -> str:
    return """# Custom Photo Booth Print Overlay Specifications (4x6" Borderless)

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
"""


def generate_client_template_kit(kit_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Write Canva/Figma starter SVGs, 300-DPI safe-zone guide PNGs, and CLIENT_OVERLAY_SPECS.md."""
    resolved_kit = (
        Path(kit_dir)
        if kit_dir is not None
        else (PROJECT_ROOT / "client_proofs" / "template_kit")
    )
    if not resolved_kit.is_absolute():
        resolved_kit = PROJECT_ROOT / resolved_kit
    resolved_kit.mkdir(parents=True, exist_ok=True)

    svg_h = resolved_kit / "Plaid_Booth_Starter_Horizontal_1800x1200.svg"
    svg_v = resolved_kit / "Plaid_Booth_Starter_Vertical_1200x1800.svg"
    png_h = resolved_kit / "SafeZone_Guide_Horizontal_1800x1200.png"
    png_v = resolved_kit / "SafeZone_Guide_Vertical_1200x1800.png"
    specs_md = resolved_kit.parent / "CLIENT_OVERLAY_SPECS.md"

    _atomic_write_text(svg_h, _build_starter_svg(1800, 1200))
    _atomic_write_text(svg_v, _build_starter_svg(1200, 1800))
    _build_single_template_guide(1800, 1200, png_h)
    _build_single_template_guide(1200, 1800, png_v)
    _atomic_write_text(specs_md, _build_client_overlay_specs_markdown())

    return {
        "kit_dir": str(resolved_kit.resolve()),
        "horizontal_svg": str(svg_h.resolve()),
        "vertical_svg": str(svg_v.resolve()),
        "horizontal_guide_png": str(png_h.resolve()),
        "vertical_guide_png": str(png_v.resolve()),
        "specs_markdown": str(specs_md.resolve()),
    }


def _make_synthetic_studio_bokeh_scene(width: int, height: int) -> Image.Image:
    """Render a realistic studio-bokeh & mixed light/dark attire test photo for proof checks."""
    im = Image.new("RGB", (width, height), (20, 28, 46))
    dr = ImageDraw.Draw(im)

    for y in range(height):
        t = y / max(1, height - 1)
        r = round(24 + 38 * t)
        g = round(32 + 28 * t)
        b = round(54 + 28 * (1.0 - t))
        dr.line([(0, y), (width - 1, y)], fill=(r, g, b))

    # Warm holiday string-light bokeh circles in upper background
    for bx, by, rad_frac, col in [
        (0.16, 0.18, 0.036, (255, 216, 152)),
        (0.32, 0.13, 0.024, (204, 204, 255)),
        (0.51, 0.16, 0.030, (255, 232, 184)),
        (0.70, 0.15, 0.040, (255, 202, 134)),
        (0.84, 0.23, 0.028, (16, 209, 183)),
    ]:
        cx, cy = width * bx, height * by
        rad = min(width, height) * rad_frac
        dr.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=col)

    # Left subject in bright cream sweater + right subject in deep navy/periwinkle attire
    dr.ellipse((width * 0.10, height * 0.44, width * 0.54, height * 1.14), fill=(242, 236, 226))
    dr.ellipse((width * 0.47, height * 0.46, width * 0.90, height * 1.14), fill=(42, 64, 102))
    dr.ellipse((width * 0.24, height * 0.22, width * 0.40, height * 0.43), fill=(224, 182, 154))
    dr.ellipse((width * 0.58, height * 0.24, width * 0.74, height * 0.45), fill=(198, 152, 124))
    return im


def verify_custom_overlays(
    cfg: Optional[Any] = None,
    out_dir: Optional[str | Path] = None,
) -> Dict[str, Any]:
    """Validate existing assets/overlay*.png without overwriting them and render 6x4 & 4x6 proofs."""
    from src.compositor import (
        apply_overlay_with_bleed,
        clamp_bleed_shrink_percent,
        get_overlay_status,
    )

    active_cfg = cfg if cfg is not None else default_config
    status = get_overlay_status(active_cfg)

    errors: List[str] = list(status.get("warnings") or [])
    for orient_key in ("landscape", "portrait"):
        entry = status.get(orient_key) or {}
        if not entry.get("exists"):
            msg = f"{orient_key} overlay does not exist at '{entry.get('path')}'"
            if msg not in errors:
                errors.append(msg)
        else:
            if not entry.get("orientation_ok"):
                msg = f"{orient_key} overlay failed orientation check ({entry.get('width')}x{entry.get('height')})"
                if not any("orientation" in e.lower() for e in errors):
                    errors.append(msg)
            if not entry.get("transparent_window_ok"):
                msg = f"{orient_key} overlay has no transparent photo window"
                if not any("transparent" in e.lower() or "opaque" in e.lower() for e in errors):
                    errors.append(msg)
            if not entry.get("aspect_ok"):
                msg = f"{orient_key} overlay failed 3:2 / 2:3 aspect ratio check ({entry.get('width')}x{entry.get('height')})"
                if not any("aspect" in e.lower() for e in errors):
                    errors.append(msg)

    if errors:
        return {
            "ok": False,
            "status": status,
            "proofs": [],
            "errors": errors,
        }

    proof_dir = Path(out_dir) if out_dir is not None else (PROJECT_ROOT / "client_proofs")
    if not proof_dir.is_absolute():
        proof_dir = PROJECT_ROOT / proof_dir
    proof_dir.mkdir(parents=True, exist_ok=True)

    land_path = Path(status["landscape"]["path"])
    port_path = Path(status["portrait"]["path"])
    bleed_l = clamp_bleed_shrink_percent(getattr(active_cfg, "bleed_shrink_percent", 0.0))
    bleed_p_raw = getattr(active_cfg, "bleed_shrink_percent_portrait", None)
    bleed_p = clamp_bleed_shrink_percent(bleed_p_raw if bleed_p_raw is not None else bleed_l)
    dpi = int(getattr(active_cfg, "dpi", 300))

    with Image.open(land_path) as ov_l:
        ov_l.load()
        comp_l = apply_overlay_with_bleed(
            _make_synthetic_studio_bokeh_scene(1800, 1200), ov_l, bleed_l
        )
    with Image.open(port_path) as ov_p:
        ov_p.load()
        comp_p = apply_overlay_with_bleed(
            _make_synthetic_studio_bokeh_scene(1200, 1800), ov_p, bleed_p
        )

    proof_h = proof_dir / "Custom_Overlay_Proof_Horizontal_6x4.jpg"
    proof_v = proof_dir / "Custom_Overlay_Proof_Vertical_4x6.jpg"

    for dest_jpg, rgb_im in ((proof_h, comp_l), (proof_v, comp_p)):
        tmp_jpg = dest_jpg.parent / f".{dest_jpg.name}.tmp.{os.getpid()}.jpg"
        try:
            rgb_im.convert("RGB").save(
                tmp_jpg, format="JPEG", quality=95, subsampling=0, dpi=(dpi, dpi), optimize=True
            )
            os.replace(tmp_jpg, dest_jpg)
        except Exception:
            try:
                if tmp_jpg.exists():
                    tmp_jpg.unlink()
            except OSError:
                pass
            raise

    return {
        "ok": True,
        "status": status,
        "proofs": [str(proof_h.resolve()), str(proof_v.resolve())],
        "errors": [],
    }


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
    parser.add_argument("--no-scrim", action="store_true", help="Disable full-bleed grounded velvet bottom scrim.")
    parser.add_argument("--no-border", action="store_true", help="Disable scalloped stitch border & corner botanicals.")
    parser.add_argument(
        "--template-guide",
        action="store_true",
        help="Also generate Photoshop/Canva bleed & safe-zone guide PNGs in assets/.",
    )
    parser.add_argument(
        "--client-kit",
        action="store_true",
        help="Generate Canva/Figma starter SVGs, safe-zone PNGs, and CLIENT_OVERLAY_SPECS.md in client_proofs/.",
    )
    parser.add_argument(
        "--verify-custom",
        action="store_true",
        help="Validate existing assets/overlay*.png without overwriting them and render 6x4 & 4x6 proofs.",
    )
    parser.add_argument("--config", default=None, help="Path to config.json (defaults to repo config.json).")
    parser.add_argument("--out-dir", default=None, help="Optional output directory override.")
    args = parser.parse_args(argv)

    cfg_obj = Config(Path(args.config)) if args.config else default_config

    if args.client_kit:
        kit_target = (Path(args.out_dir) / "template_kit") if args.out_dir else None
        kit_res = generate_client_template_kit(kit_dir=kit_target)
        print("Party Print Booth - Client Template Kit Generated")
        print(f"  Horizontal SVG  : {_ascii_safe(kit_res['horizontal_svg'])}")
        print(f"  Vertical SVG    : {_ascii_safe(kit_res['vertical_svg'])}")
        print(f"  Horizontal PNG  : {_ascii_safe(kit_res['horizontal_guide_png'])}")
        print(f"  Vertical PNG    : {_ascii_safe(kit_res['vertical_guide_png'])}")
        print(f"  Client Specs MD : {_ascii_safe(kit_res['specs_markdown'])}")

    if args.verify_custom:
        ver_res = verify_custom_overlays(cfg=cfg_obj, out_dir=args.out_dir)
        if not ver_res["ok"]:
            print("[FAIL] Custom Overlay Verification Failed:")
            for err in ver_res["errors"]:
                print(f"  - {_ascii_safe(err)}")
            return 1
        print("[PASS] Custom Overlay Verification Succeeded (existing assets/ preserved)")
        for prf in ver_res["proofs"]:
            print(f"  Proof Rendered  : {_ascii_safe(prf)}")
        return 0

    if args.client_kit:
        return 0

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
