"""Generate distinct 300-DPI RGBA Landscape (1800x1200) & Portrait (1200x1800) overlays.

Canon SELPHY CP1500 borderless 4x6 prints require separate, purpose-formatted overlays
for horizontal (6"x4" = 1800x1200) and vertical (4"x6" = 1200x1800) photos so text and
logos stay upright, crisp, inside the 3% borderless safe zone, and properly proportioned
for each aspect ratio (wide horizontal footer bar vs narrow centered vertical stack).

CLI Usage:
    python build_overlays.py
    python build_overlays.py --title "WINTER GALA 2026" --subtitle "Columbus, OH"
    python build_overlays.py --logo assets/logo.png --template-guide
"""

from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageColor, ImageDraw, ImageFont

from src.config import Config, PROJECT_ROOT, config as default_config

DEFAULT_BRANDING: Dict[str, Any] = {
    "title": "HOLIDAY PARTY 2026",
    "subtitle": "",
    "logo_path": "assets/logo.png",
    "text_color": "#FFF8E7",
    "accent_color": "#D4AF37",
    "bottom_scrim": True,
    "border_frame": True,
}

# Exact Canon SELPHY CP1500 physical overspray crop on 1800x1200 / 1200x1800 @ 300 DPI:
# ~47 px along the 1800 px long edge (2.60%) and ~25 px along the 1200 px short edge (2.07%).
OVERSPRAY_LONG_PX = 48
OVERSPRAY_SHORT_PX = 26


def _parse_rgba(color_str: str, fallback: Tuple[int, int, int, int]) -> Tuple[int, int, int, int]:
    try:
        rgb = ImageColor.getrgb(str(color_str).strip())
        if len(rgb) == 4:
            return (int(rgb[0]), int(rgb[1]), int(rgb[2]), int(rgb[3]))
        return (int(rgb[0]), int(rgb[1]), int(rgb[2]), 255)
    except Exception:
        return fallback


def _tint(rgb: Tuple[int, int, int, int], factor: float, alpha: int) -> Tuple[int, int, int, int]:
    """Lighten (factor > 1) or darken (factor < 1) an RGBA base color."""
    r, g, b, _ = rgb
    if factor >= 1.0:
        t = min(1.0, factor - 1.0)
        nr = round(r + (255 - r) * t)
        ng = round(g + (255 - g) * t)
        nb = round(b + (255 - b) * t)
    else:
        nr = round(r * max(0.0, factor))
        ng = round(g * max(0.0, factor))
        nb = round(b * max(0.0, factor))
    return (max(0, min(255, nr)), max(0, min(255, ng)), max(0, min(255, nb)), max(0, min(255, alpha)))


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


def _load_title_font(size_px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return _load_font(
        ("georgiab.ttf", "georgia.ttf", "segoeuib.ttf", "arialbd.ttf", "DejaVuSerif-Bold.ttf", "DejaVuSans-Bold.ttf"),
        size_px,
    )


def _load_subtitle_font(size_px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return _load_font(
        ("segoeui.ttf", "georgia.ttf", "arial.ttf", "DejaVuSans.ttf"),
        size_px,
    )


def _measure_tracked_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: Any,
    tracking_px: float = 0.0,
) -> Tuple[float, float]:
    if not text:
        return (0.0, 0.0)
    if tracking_px <= 0.0 or len(text) <= 1:
        bbox = draw.textbbox((0, 0), text, font=font)
        return (float(bbox[2] - bbox[0]), float(bbox[3] - bbox[1]))

    total_w = 0.0
    max_h = 0.0
    for idx, ch in enumerate(text):
        cb = draw.textbbox((0, 0), ch, font=font)
        adv = draw.textlength(ch, font=font) if hasattr(draw, "textlength") else float(cb[2] - cb[0])
        total_w += adv
        if idx < len(text) - 1:
            total_w += tracking_px
        max_h = max(max_h, float(cb[3] - cb[1]))
    return (total_w, max_h)


def _draw_tracked_text(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    text: str,
    font: Any,
    fill: Tuple[int, int, int, int],
    tracking_px: float = 0.0,
    shadow_offset: int = 3,
) -> None:
    """Render crisp text with subtle dark drop-shadow for legibility on bright clothing."""
    if not text:
        return
    shadow_alpha = min(175, round(fill[3] * 0.68))
    shadow_fill = (8, 10, 14, shadow_alpha)

    if tracking_px <= 0.0 or len(text) <= 1:
        if shadow_offset > 0:
            draw.text((x + shadow_offset, y + shadow_offset), text, font=font, fill=shadow_fill)
        draw.text((x, y), text, font=font, fill=fill)
        return

    cursor_x = x
    for ch in text:
        if shadow_offset > 0:
            draw.text((cursor_x + shadow_offset, y + shadow_offset), ch, font=font, fill=shadow_fill)
        draw.text((cursor_x, y), ch, font=font, fill=fill)
        adv = draw.textlength(ch, font=font) if hasattr(draw, "textlength") else float(draw.textbbox((0, 0), ch, font=font)[2])
        cursor_x += adv + tracking_px


def _wrap_text_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: Any,
    max_width: float,
    tracking_px: float = 0.0,
    max_lines: int = 2,
) -> List[str]:
    words = text.split()
    if not words:
        return []
    lines: List[str] = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        w, _ = _measure_tracked_text(draw, candidate, font, tracking_px)
        if w <= max_width or len(lines) + 1 >= max_lines:
            if w <= max_width:
                current = candidate
            else:
                lines.append(current)
                current = " ".join(words[words.index(word):])
                break
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines[:max_lines]


def _fit_title_block(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: float,
    preferred_size: int,
    min_size: int,
    tracking_ratio: float,
    allow_two_lines: bool,
) -> Tuple[Any, float, List[str], float]:
    """Select font size and 1-2 line wrap guaranteed to fit within max_width."""
    clean = (text or "").strip()
    if not clean:
        f = _load_title_font(preferred_size)
        return f, 0.0, [], 0.0

    for size in range(preferred_size, min_size - 1, -4):
        font = _load_title_font(size)
        tracking = round(size * tracking_ratio, 2)
        w1, h1 = _measure_tracked_text(draw, clean, font, tracking)
        if w1 <= max_width:
            return font, tracking, [clean], h1

        if allow_two_lines and " " in clean:
            wrapped = _wrap_text_lines(draw, clean, font, max_width, tracking, max_lines=2)
            widest = max(_measure_tracked_text(draw, ln, font, tracking)[0] for ln in wrapped)
            if widest <= max_width:
                line_h = max(_measure_tracked_text(draw, ln, font, tracking)[1] for ln in wrapped)
                return font, tracking, wrapped, line_h

    font = _load_title_font(min_size)
    tracking = 0.0
    lines = _wrap_text_lines(draw, clean, font, max_width, 0.0, max_lines=2 if allow_two_lines else 1)
    line_h = max((_measure_tracked_text(draw, ln, font, 0.0)[1] for ln in lines), default=float(min_size))
    return font, tracking, lines, line_h


def _draw_star_sparkle(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    r_long: float,
    r_short: float,
    r_diag: float,
    fill_main: Tuple[int, int, int, int],
    fill_core: Tuple[int, int, int, int],
) -> None:
    pts = []
    for i in range(16):
        angle = i * (math.pi / 8.0)
        if i % 4 == 0:
            r = r_long
        elif i % 4 == 2:
            r = r_diag
        else:
            r = r_short
        pts.append((cx + math.cos(angle) * r, cy + math.sin(angle) * r))
    draw.polygon(pts, fill=fill_main)
    core = r_short * 1.15
    draw.polygon([(cx, cy - core), (cx + core, cy), (cx, cy + core), (cx - core, cy)], fill=fill_core)


def _draw_diamond(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    fill: Tuple[int, int, int, int],
) -> None:
    draw.polygon([(cx, cy - ry), (cx + rx, cy), (cx, cy + ry), (cx - rx, cy)], fill=fill)


def _draw_bottom_scrim(
    base_img: Image.Image,
    m_outer: int,
    scrim_height: int,
    max_alpha: int,
    has_border: bool,
) -> None:
    """Render a smooth dark lower gradient inside the safe perimeter (zero outer-edge seam)."""
    W, H = base_img.size
    if scrim_height <= 0 or max_alpha <= 0:
        return

    scrim_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(scrim_layer)

    y_bottom = H - m_outer
    y_top = max(H // 2 + 20, y_bottom - scrim_height)
    span = max(1, y_bottom - y_top)

    for y in range(y_top, y_bottom + 1):
        t = (y - y_top) / span
        # Smooth ease-in curve so transition into clear photo interior is imperceptible
        eased = t * t * (3.0 - 2.0 * t)
        # If no border frame, gently feather the bottom-most 24px back down to alpha=0
        if not has_border and (y_bottom - y) < 36:
            eased *= (y_bottom - y) / 36.0
        alpha = max(0, min(255, round(max_alpha * eased)))
        if alpha <= 0:
            continue
        x_pad = m_outer if has_border else (m_outer + round((1.0 - eased) * 20))
        sdraw.line([(x_pad, y), (W - x_pad, y)], fill=(10, 12, 18, alpha), width=1)

    composited = Image.alpha_composite(base_img, scrim_layer)
    base_img.paste(composited, (0, 0))


def _draw_holiday_border(
    draw: ImageDraw.ImageDraw,
    W: int,
    H: int,
    ss: int,
    m_outer: int,
    m_inner: int,
    accent_rgba: Tuple[int, int, int, int],
) -> None:
    """Draw metallic double border + 4-corner Art-Deco filigree & 8-point holiday stars."""
    gold_rich = _tint(accent_rgba, 0.96, 226)
    gold_bright = _tint(accent_rgba, 1.35, 242)
    gold_soft = _tint(accent_rgba, 1.12, 182)
    gold_spec = _tint(accent_rgba, 1.65, 250)

    gap_c = 44 * ss
    w_outer = 5
    w_spec = 2
    w_inner = 3

    for y_line, y_hi in [(m_outer, m_outer - 1), (H - m_outer, H - m_outer - 1)]:
        draw.line([(m_outer + gap_c, y_line), (W - m_outer - gap_c, y_line)], fill=gold_rich, width=w_outer)
        draw.line([(m_outer + gap_c, y_hi), (W - m_outer - gap_c, y_hi)], fill=gold_bright, width=w_spec)
    for x_line, x_hi in [(m_outer, m_outer - 1), (W - m_outer, W - m_outer - 1)]:
        draw.line([(x_line, m_outer + gap_c), (x_line, H - m_outer - gap_c)], fill=gold_rich, width=w_outer)
        draw.line([(x_hi, m_outer + gap_c), (x_hi, H - m_outer - gap_c)], fill=gold_bright, width=w_spec)

    chamfer = 16 * ss
    inner_poly = [
        (m_inner + chamfer, m_inner),
        (W - m_inner - chamfer, m_inner),
        (W - m_inner, m_inner + chamfer),
        (W - m_inner, H - m_inner - chamfer),
        (W - m_inner - chamfer, H - m_inner),
        (m_inner + chamfer, H - m_inner),
        (m_inner, H - m_inner - chamfer),
        (m_inner, m_inner + chamfer),
        (m_inner + chamfer, m_inner),
    ]
    draw.line(inner_poly, fill=gold_soft, width=w_inner, joint="curve")

    corners = [
        (m_outer, m_outer, +1, +1),
        (W - m_outer, m_outer, -1, +1),
        (m_outer, H - m_outer, +1, -1),
        (W - m_outer, H - m_outer, -1, -1),
    ]
    step = 10 * ss
    inset_step = 24 * ss
    for cx, cy, sx, sy in corners:
        p_h = [
            (cx + sx * gap_c, cy),
            (cx + sx * inset_step, cy),
            (cx + sx * inset_step, cy + sy * step),
            (cx + sx * step, cy + sy * step),
            (cx + sx * step, cy + sy * inset_step),
            (cx, cy + sy * inset_step),
            (cx, cy + sy * gap_c),
        ]
        draw.line(p_h, fill=gold_bright, width=w_inner + 1)

        ix = cx + sx * (18 * ss)
        iy = cy + sy * (18 * ss)
        fl = 48 * ss
        draw.line([(ix + sx * (14 * ss), iy), (ix + sx * fl, iy)], fill=gold_soft, width=2)
        draw.line([(ix, iy + sy * (14 * ss)), (ix, iy + sy * fl)], fill=gold_soft, width=2)

        _draw_star_sparkle(
            draw,
            cx + sx * (5 * ss),
            cy + sy * (5 * ss),
            r_long=15 * ss,
            r_short=3.0 * ss,
            r_diag=8.5 * ss,
            fill_main=gold_bright,
            fill_core=gold_spec,
        )
        _draw_diamond(draw, cx + sx * (gap_c + 2 * ss), cy, 4.5 * ss, 4.5 * ss, fill=gold_bright)
        _draw_diamond(draw, cx, cy + sy * (gap_c + 2 * ss), 4.5 * ss, 4.5 * ss, fill=gold_bright)

        for dx, dy in [(ix + sx * (fl + 7 * ss), iy), (ix, iy + sy * (fl + 7 * ss))]:
            r_dot = 2.4 * ss
            draw.ellipse((dx - r_dot, dy - r_dot, dx + r_dot, dy + r_dot), fill=gold_bright)

    mid_offset = (m_outer + m_inner) / 2.0
    for mx, my, rx, ry in [
        (W / 2.0, mid_offset, 7 * ss, 3.5 * ss),
        (W / 2.0, H - mid_offset, 7 * ss, 3.5 * ss),
        (mid_offset, H / 2.0, 3.5 * ss, 7 * ss),
        (W - mid_offset, H / 2.0, 3.5 * ss, 7 * ss),
    ]:
        _draw_diamond(draw, mx, my, rx, ry, fill=gold_bright)


def _load_optional_logo(logo_path: Optional[Path], max_w: int, max_h: int) -> Optional[Image.Image]:
    if logo_path is None or not logo_path.is_file():
        return None
    try:
        with Image.open(logo_path) as im:
            im.load()
            rgba = im.convert("RGBA")
        if rgba.width <= 0 or rgba.height <= 0:
            return None
        scale = min(max_w / rgba.width, max_h / rgba.height)
        nw = max(1, round(rgba.width * scale))
        nh = max(1, round(rgba.height * scale))
        return rgba.resize((nw, nh), Image.Resampling.LANCZOS)
    except Exception:
        return None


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
    text_rgba: Tuple[int, int, int, int],
    accent_rgba: Tuple[int, int, int, int],
    bottom_scrim: bool,
    border_frame: bool,
) -> Path:
    """Render 1800x1200 wide horizontal footer overlay (2x supersampled)."""
    width, height = 1800, 1200
    ss = 2
    W, H = width * ss, height * ss
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    m_outer = 40 * ss
    m_inner = 50 * ss
    pad_x = m_inner + 42 * ss
    pad_bottom = m_inner + 22 * ss

    clean_title = (title or "").strip()
    clean_sub = (subtitle or "").strip()
    logo_img = _load_optional_logo(logo_path, max_w=260 * ss, max_h=72 * ss)
    has_footer_content = bool(clean_title or clean_sub or logo_img is not None)

    if bottom_scrim and has_footer_content:
        _draw_bottom_scrim(img, m_outer=m_outer, scrim_height=185 * ss, max_alpha=122, has_border=border_frame)

    draw = ImageDraw.Draw(img)
    if border_frame:
        _draw_holiday_border(draw, W, H, ss, m_outer, m_inner, accent_rgba)

    gold_bright = _tint(accent_rgba, 1.32, 236)

    if logo_img is not None:
        # Horizontal split bar: Logo anchored bottom-left, upright Title + Subtitle bottom-right
        lx = pad_x
        ly = H - pad_bottom - logo_img.height
        img.alpha_composite(logo_img, dest=(lx, ly))
        draw = ImageDraw.Draw(img)

        avail_right_w = (W - pad_x) - (lx + logo_img.width + 48 * ss)
        if (clean_title or clean_sub) and avail_right_w > 200:
            t_font, t_track, t_lines, t_lh = _fit_title_block(
                draw, clean_title, avail_right_w, preferred_size=33 * ss, min_size=18 * ss,
                tracking_ratio=0.10, allow_two_lines=False,
            )
            s_font = _load_subtitle_font(19 * ss)
            s_track = 1.5 * ss
            sub_w, sub_h = _measure_tracked_text(draw, clean_sub, s_font, s_track) if clean_sub else (0.0, 0.0)

            cursor_bottom = float(H - pad_bottom)
            if clean_sub:
                sy = cursor_bottom - sub_h
                sx = (W - pad_x) - sub_w
                _draw_tracked_text(draw, sx, sy, clean_sub, s_font, _tint(text_rgba, 0.95, 228), s_track, shadow_offset=2 * ss)
                cursor_bottom = sy - 10 * ss

            for ln in reversed(t_lines):
                lw, lh = _measure_tracked_text(draw, ln, t_font, t_track)
                ty = cursor_bottom - max(t_lh, lh)
                tx = (W - pad_x) - lw
                _draw_tracked_text(draw, tx, ty, ln, t_font, text_rgba, t_track, shadow_offset=3 * ss)
                cursor_bottom = ty - 8 * ss
    elif clean_title or clean_sub:
        # Wide centered horizontal editorial footer with flanking gold wing rules
        avail_w = float(W - 2 * pad_x - 220 * ss)
        t_font, t_track, t_lines, t_lh = _fit_title_block(
            draw, clean_title, avail_w, preferred_size=31 * ss, min_size=18 * ss,
            tracking_ratio=0.13, allow_two_lines=False,
        )
        s_font = _load_subtitle_font(18 * ss)
        s_track = 1.6 * ss
        sub_w, sub_h = _measure_tracked_text(draw, clean_sub, s_font, s_track) if clean_sub else (0.0, 0.0)

        cursor_bottom = float(H - pad_bottom)
        if clean_sub:
            sy = cursor_bottom - sub_h
            sx = (W - sub_w) / 2.0
            _draw_tracked_text(draw, sx, sy, clean_sub, s_font, _tint(text_rgba, 0.95, 228), s_track, shadow_offset=2 * ss)
            cursor_bottom = sy - 10 * ss

        if t_lines:
            ln = t_lines[0]
            lw, lh = _measure_tracked_text(draw, ln, t_font, t_track)
            ty = cursor_bottom - max(t_lh, lh)
            tx = (W - lw) / 2.0
            _draw_tracked_text(draw, tx, ty, ln, t_font, text_rgba, t_track, shadow_offset=3 * ss)

            # Flanking horizontal wing rules & diamonds tailored to wide 1800px format
            mid_y = ty + max(t_lh, lh) * 0.56
            wing_gap = 22 * ss
            wing_len = min(115 * ss, max(28 * ss, int((tx - pad_x - wing_gap))))
            if wing_len >= 28 * ss:
                lx1 = tx - wing_gap
                lx0 = lx1 - wing_len
                rx0 = tx + lw + wing_gap
                rx1 = rx0 + wing_len
                draw.line([(lx0, mid_y), (lx1 - 8 * ss, mid_y)], fill=gold_bright, width=2)
                draw.line([(rx0 + 8 * ss, mid_y), (rx1, mid_y)], fill=gold_bright, width=2)
                _draw_diamond(draw, lx1 - 3 * ss, mid_y, 4.5 * ss, 3.2 * ss, fill=gold_bright)
                _draw_diamond(draw, rx0 + 3 * ss, mid_y, 4.5 * ss, 3.2 * ss, fill=gold_bright)

    final_rgba = img.resize((width, height), Image.Resampling.LANCZOS)
    _atomic_save_png(final_rgba, dest_path)
    return dest_path


def build_portrait_overlay(
    dest_path: Path,
    title: str,
    subtitle: str,
    logo_path: Optional[Path],
    text_rgba: Tuple[int, int, int, int],
    accent_rgba: Tuple[int, int, int, int],
    bottom_scrim: bool,
    border_frame: bool,
) -> Path:
    """Render 1200x1800 narrow vertical stacked footer overlay (never rotated/squashed)."""
    width, height = 1200, 1800
    ss = 2
    W, H = width * ss, height * ss
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    m_outer = 40 * ss
    m_inner = 50 * ss
    pad_x = m_inner + 36 * ss
    pad_bottom = m_inner + 24 * ss

    clean_title = (title or "").strip()
    clean_sub = (subtitle or "").strip()
    logo_img = _load_optional_logo(logo_path, max_w=200 * ss, max_h=64 * ss)
    has_footer_content = bool(clean_title or clean_sub or logo_img is not None)

    if bottom_scrim and has_footer_content:
        scrim_px = (255 * ss) if (logo_img is not None or clean_sub) else (195 * ss)
        _draw_bottom_scrim(img, m_outer=m_outer, scrim_height=scrim_px, max_alpha=126, has_border=border_frame)

    draw = ImageDraw.Draw(img)
    if border_frame:
        _draw_holiday_border(draw, W, H, ss, m_outer, m_inner, accent_rgba)

    gold_bright = _tint(accent_rgba, 1.32, 238)
    gold_spec = _tint(accent_rgba, 1.65, 250)

    # Compact centered upright vertical stack fitted cleanly within narrow 1200px width
    max_text_w = float(W - 2 * pad_x)
    cursor_bottom = float(H - pad_bottom)

    if clean_sub:
        s_font = _load_subtitle_font(18 * ss)
        s_track = 1.2 * ss
        sub_lines = _wrap_text_lines(draw, clean_sub, s_font, max_text_w, s_track, max_lines=2)
        for sln in reversed(sub_lines):
            sw, sh = _measure_tracked_text(draw, sln, s_font, s_track)
            sy = cursor_bottom - sh
            sx = (W - sw) / 2.0
            _draw_tracked_text(draw, sx, sy, sln, s_font, _tint(text_rgba, 0.95, 228), s_track, shadow_offset=2 * ss)
            cursor_bottom = sy - 8 * ss
        cursor_bottom -= 4 * ss

    if clean_title:
        t_font, t_track, t_lines, t_lh = _fit_title_block(
            draw, clean_title, max_text_w, preferred_size=28 * ss, min_size=17 * ss,
            tracking_ratio=0.10, allow_two_lines=True,
        )
        for ln in reversed(t_lines):
            lw, lh = _measure_tracked_text(draw, ln, t_font, t_track)
            ty = cursor_bottom - max(t_lh, lh)
            tx = (W - lw) / 2.0
            _draw_tracked_text(draw, tx, ty, ln, t_font, text_rgba, t_track, shadow_offset=3 * ss)
            cursor_bottom = ty - 8 * ss

        # Compact centered gold divider ornament above stacked portrait title
        div_y = cursor_bottom - 10 * ss
        cx = W / 2.0
        arm = 46 * ss
        draw.line([(cx - arm, div_y), (cx - 10 * ss, div_y)], fill=gold_bright, width=2)
        draw.line([(cx + 10 * ss, div_y), (cx + arm, div_y)], fill=gold_bright, width=2)
        _draw_star_sparkle(draw, cx, div_y, r_long=8 * ss, r_short=2.2 * ss, r_diag=5.0 * ss, fill_main=gold_bright, fill_core=gold_spec)
        cursor_bottom = div_y - 16 * ss

    if logo_img is not None:
        lx = (W - logo_img.width) // 2
        ly = round(cursor_bottom - logo_img.height)
        img.alpha_composite(logo_img, dest=(lx, ly))

    final_rgba = img.resize((width, height), Image.Resampling.LANCZOS)
    _atomic_save_png(final_rgba, dest_path)
    return dest_path


def _build_single_template_guide(width: int, height: int, dest_path: Path) -> Path:
    """Create a 300-DPI Photoshop/Canva bleed & safe-zone guide PNG."""
    is_landscape = width >= height
    trim_x = OVERSPRAY_LONG_PX if is_landscape else OVERSPRAY_SHORT_PX
    trim_y = OVERSPRAY_SHORT_PX if is_landscape else OVERSPRAY_LONG_PX
    safe_x = round(width * 0.035)   # 3.5% safe inset
    safe_y = round(height * 0.035)

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # 1. Outer Red Overspray Trim Band (cropped off by SELPHY CP1500 borderless overspray)
    red_fill = (220, 38, 38, 115)
    draw.rectangle((0, 0, width - 1, trim_y - 1), fill=red_fill)
    draw.rectangle((0, height - trim_y, width - 1, height - 1), fill=red_fill)
    draw.rectangle((0, trim_y, trim_x - 1, height - trim_y - 1), fill=red_fill)
    draw.rectangle((width - trim_x, trim_y, width - 1, height - trim_y - 1), fill=red_fill)

    # 2. Amber Mechanical Tolerance Buffer (between physical paper edge and green safe zone)
    amber_fill = (245, 158, 11, 75)
    if safe_y > trim_y:
        draw.rectangle((trim_x, trim_y, width - trim_x - 1, safe_y - 1), fill=amber_fill)
        draw.rectangle((trim_x, height - safe_y, width - trim_x - 1, height - trim_y - 1), fill=amber_fill)
    if safe_x > trim_x:
        draw.rectangle((trim_x, safe_y, safe_x - 1, height - safe_y - 1), fill=amber_fill)
        draw.rectangle((width - safe_x, safe_y, width - trim_x - 1, height - safe_y - 1), fill=amber_fill)

    # 3. Physical Tear-Off Boundary & Safe Zone Outlines
    draw.rectangle((trim_x, trim_y, width - trim_x - 1, height - trim_y - 1), outline=(239, 68, 68, 240), width=2)
    draw.rectangle((safe_x, safe_y, width - safe_x - 1, height - safe_y - 1), outline=(16, 185, 129, 245), width=3)

    # Center registration crosshairs
    cx, cy = width // 2, height // 2
    draw.line([(cx - 35, cy), (cx + 35, cy)], fill=(16, 185, 129, 190), width=2)
    draw.line([(cx, cy - 35), (cx, cy + 35)], fill=(16, 185, 129, 190), width=2)

    # Legend badge at top-left of safe zone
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

    h_font = _load_subtitle_font(21)
    b_font = _load_subtitle_font(16)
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


def _resolve_branding(
    active_cfg: Any,
    title: Optional[str],
    subtitle: Optional[str],
    logo_path: Optional[str | Path],
    text_color: Optional[str],
    accent_color: Optional[str],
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
    if text_color is not None:
        merged["text_color"] = str(text_color)
    if accent_color is not None:
        merged["accent_color"] = str(accent_color)
    if bottom_scrim is not None:
        merged["bottom_scrim"] = bool(bottom_scrim)
    if border_frame is not None:
        merged["border_frame"] = bool(border_frame)

    return merged


def generate_overlays(
    title: Optional[str] = None,
    subtitle: Optional[str] = None,
    logo_path: Optional[str | Path] = None,
    text_color: Optional[str] = None,
    accent_color: Optional[str] = None,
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
        text_color=text_color,
        accent_color=accent_color,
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

    raw_logo = str(branding.get("logo_path") or "").strip()
    resolved_logo: Optional[Path] = None
    if raw_logo:
        lp = Path(os.path.expanduser(os.path.expandvars(raw_logo)))
        resolved_logo = lp if lp.is_absolute() else (PROJECT_ROOT / lp)

    text_rgba = _parse_rgba(str(branding["text_color"]), (255, 248, 231, 255))
    accent_rgba = _parse_rgba(str(branding["accent_color"]), (212, 175, 55, 255))

    build_landscape_overlay(
        dest_path=land_dest,
        title=str(branding.get("title", "")),
        subtitle=str(branding.get("subtitle", "")),
        logo_path=resolved_logo,
        text_rgba=text_rgba,
        accent_rgba=accent_rgba,
        bottom_scrim=bool(branding.get("bottom_scrim", True)),
        border_frame=bool(branding.get("border_frame", True)),
    )
    build_portrait_overlay(
        dest_path=port_dest,
        title=str(branding.get("title", "")),
        subtitle=str(branding.get("subtitle", "")),
        logo_path=resolved_logo,
        text_rgba=text_rgba,
        accent_rgba=accent_rgba,
        bottom_scrim=bool(branding.get("bottom_scrim", True)),
        border_frame=bool(branding.get("border_frame", True)),
    )

    guides: List[Path] = []
    if template_guide:
        guides = generate_template_guides(guide_dir)

    return {
        "landscape_path": str(land_dest.resolve()),
        "portrait_path": str(port_dest.resolve()),
        "landscape_size": (1800, 1200),
        "portrait_size": (1200, 1800),
        "logo_used": bool(resolved_logo and resolved_logo.is_file()),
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
    parser.add_argument("--subtitle", default=None, help="Optional secondary line / date / venue.")
    parser.add_argument("--logo", default=None, help="Path to transparent PNG logo (optional).")
    parser.add_argument("--text-color", default=None, help="Hex color for footer text (e.g. #FFF8E7).")
    parser.add_argument("--accent-color", default=None, help="Hex color for metallic border/accents (e.g. #D4AF37).")
    parser.add_argument("--no-scrim", action="store_true", help="Disable subtle dark bottom text scrim.")
    parser.add_argument("--no-border", action="store_true", help="Disable metallic double border & corner stars.")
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
        text_color=args.text_color,
        accent_color=args.accent_color,
        bottom_scrim=False if args.no_scrim else None,
        border_frame=False if args.no_border else None,
        template_guide=bool(args.template_guide),
        cfg=cfg_obj,
        output_dir=args.out_dir,
    )

    print("Party Print Booth - Overlay Generator Complete")
    print(f"  Landscape (1800x1200) : {_ascii_safe(res['landscape_path'])}")
    print(f"  Portrait  (1200x1800) : {_ascii_safe(res['portrait_path'])}")
    print(
        f"  Branding              : title='{_ascii_safe(res['branding'].get('title', ''))}', "
        f"subtitle='{_ascii_safe(res['branding'].get('subtitle', ''))}', "
        f"logo_used={res['logo_used']}"
    )
    for g in res["template_guides"]:
        print(f"  Template Guide        : {_ascii_safe(g)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
