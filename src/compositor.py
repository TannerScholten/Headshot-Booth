"""4x6" (3:2 / 2:3) Pillow image compositor for Party Print Booth.

Responsibilities:
- Decode incoming keeper JPEGs in memory and normalize orientation via EXIF transpose.
- Center-crop to 3:2 (1800x1200 landscape) or 2:3 (1200x1800 portrait) using single-pass
  subpixel LANCZOS resampling so the underlying photograph always bleeds edge-to-edge.
- Optionally alpha-composite purpose-formatted transparent RGBA PNG overlays
  (assets/overlay.png for landscape, assets/overlay_portrait.png for portrait), guarding
  against landscape/portrait overlay orientation mismatches so text is never squashed or
  stretched, and inset-scaling by bleed_shrink_percent / bleed_shrink_percent_portrait
  (0.0..3.0% per edge) so SELPHY CP1500 borderless overspray never clips branding.
- Expose fast mtime-cached get_overlay_status() diagnostics for HUD state polling.
- Save untouched raw bytes to shoot_folders/originals/ and 4:4:4 300-DPI JPEGs to
  shoot_folders/framed/ via atomic temp-file + fsync + os.replace writes.
"""

from __future__ import annotations

from dataclasses import dataclass
import io
import logging
import os
from pathlib import Path
import re
import threading
from typing import Any, Dict, List, Optional, Tuple
import uuid

from PIL import Image, ImageOps

from src.config import PROJECT_ROOT, config as default_config

logger = logging.getLogger(__name__)

_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9_-]+")
_MULTI_UNDERSCORE_RE = re.compile(r"_+")

_STATUS_CACHE_LOCK = threading.Lock()
_OVERLAY_PROBE_CACHE: Dict[str, Tuple[int, int, Dict[str, Any], Optional[str]]] = {}


@dataclass(frozen=True)
class CompositeResult:
    """Metadata and output file paths produced for a composited keeper."""

    job_number: int
    filename: str
    original_path: str
    framed_path: str
    orientation: str  # "landscape" | "portrait"
    width: int
    height: int
    overlay_applied: bool
    bleed_shrink_percent: float

    @property
    def original_file(self) -> Path:
        return Path(self.original_path)

    @property
    def framed_file(self) -> Path:
        return Path(self.framed_path)


def sanitize_stem(original_filename: str) -> str:
    """Return a filesystem- and URL-safe filename stem."""
    raw_name = Path(original_filename or "keeper.jpg").name
    stem = Path(raw_name).stem
    cleaned = _SAFE_STEM_RE.sub("_", stem)
    cleaned = _MULTI_UNDERSCORE_RE.sub("_", cleaned).strip("._-")
    if not cleaned:
        cleaned = "keeper"
    return cleaned[:64]


def build_canonical_filename(job_number: int, original_filename: str) -> str:
    """Format canonical '{job_number:04d}_{safe_stem}.jpg' without double-prefixing."""
    prefix = f"{int(job_number):04d}_"
    stem = sanitize_stem(original_filename)
    if stem.startswith(prefix) and len(stem) > len(prefix):
        return f"{stem}.jpg"
    return f"{prefix}{stem}.jpg"


def center_crop_resize(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    """Single-pass subpixel center-crop ('Cover') and LANCZOS resize to (target_w, target_h)."""
    if target_w <= 0 or target_h <= 0:
        raise ValueError(f"Invalid target dimensions: {target_w}x{target_h}")

    rgb = img.convert("RGB")
    src_w, src_h = rgb.size
    if src_w <= 0 or src_h <= 0:
        raise ValueError(f"Invalid source image dimensions: {src_w}x{src_h}")

    src_aspect = src_w / src_h
    dst_aspect = target_w / target_h

    if abs(src_aspect - dst_aspect) < 1e-6:
        box = (0.0, 0.0, float(src_w), float(src_h))
    elif src_aspect > dst_aspect:
        # Source is wider than target aspect: trim left/right symmetrically.
        crop_w = src_h * dst_aspect
        x0 = (src_w - crop_w) / 2.0
        box = (x0, 0.0, x0 + crop_w, float(src_h))
    else:
        # Source is taller than target aspect: trim top/bottom symmetrically.
        crop_h = src_w / dst_aspect
        y0 = (src_h - crop_h) / 2.0
        box = (0.0, y0, float(src_w), y0 + crop_h)

    return rgb.resize((target_w, target_h), Image.Resampling.LANCZOS, box=box)


def clamp_bleed_shrink_percent(value: float) -> float:
    """Clamp bleed_shrink_percent strictly to [0.0, 3.0]."""
    return max(0.0, min(3.0, float(value)))


def is_overlay_orientation_compatible(
    expected_orientation: str,
    ov_width: int,
    ov_height: int,
) -> bool:
    """Return False if overlay aspect orientation opposes expected_orientation."""
    if ov_width <= 0 or ov_height <= 0:
        return False
    if expected_orientation == "portrait" and ov_width > ov_height:
        return False
    if expected_orientation == "landscape" and ov_height > ov_width:
        return False
    return True


def inspect_overlay_transparency_and_aspect(
    im: Image.Image,
    expected_orientation: str,
) -> Tuple[bool, bool, bool, Optional[str]]:
    """Inspect overlay orientation, central photo window transparency, and 3:2 / 2:3 aspect ratio.

    Returns (orient_ok, transparent_ok, aspect_ok, warning_message_or_None).
    """
    w, h = int(im.width), int(im.height)
    orient_ok = is_overlay_orientation_compatible(expected_orientation, w, h)

    expected_ratio = 1.5 if expected_orientation == "landscape" else (2.0 / 3.0)
    actual_ratio = (w / h) if h > 0 else 0.0
    aspect_ok = (w > 0 and h > 0) and (abs(actual_ratio - expected_ratio) <= 0.025)

    transparent_ok = False
    min_alpha = 255
    if w > 0 and h > 0:
        x0 = int(w * 0.30)
        x1 = max(x0 + 1, int(w * 0.70))
        y0 = int(h * 0.20)
        y1 = max(y0 + 1, int(h * 0.65))
        window_rgba = im.convert("RGBA").crop((x0, y0, x1, y1))
        extrema = window_rgba.getchannel("A").getextrema()
        min_alpha = int(extrema[0]) if extrema is not None else 255
        transparent_ok = min_alpha < 255

    reasons: List[str] = []
    if not orient_ok:
        expected_dims = "1800x1200" if expected_orientation == "landscape" else "1200x1800"
        reasons.append(
            f"orientation mismatch ({w}x{h} px; expected {expected_dims} {expected_orientation})"
        )
    elif not aspect_ok:
        expected_dims = "1800x1200 (3:2)" if expected_orientation == "landscape" else "1200x1800 (2:3)"
        reasons.append(
            f"aspect ratio {actual_ratio:.3f} differs from {expected_dims} ({expected_ratio:.3f}) on {w}x{h} px PNG"
        )

    if not transparent_ok:
        reasons.append(
            f"opaque center photo window detected (min alpha={min_alpha} == 255 in central 40%x45% area; "
            f"re-export PNG from Canva/Figma with 'Transparent background' enabled)"
        )

    warn = "; ".join(reasons) if reasons else None
    return (orient_ok, transparent_ok, aspect_ok, warn)


def _build_overlay_layer(
    target_w: int,
    target_h: int,
    overlay_img: Image.Image,
    bleed_shrink_percent: float = 0.0,
    extend_opaque_border: bool = False,
) -> Image.Image:
    """Build a (target_w, target_h) RGBA overlay layer with optional bleed inset/extension."""
    p = clamp_bleed_shrink_percent(bleed_shrink_percent)

    # Always convert to RGBA BEFORE resize so palette-transparency ('P') PNGs decode
    # properly and Pillow uses premultiplied-alpha LANCZOS without dark text halos.
    ov_rgba = overlay_img.convert("RGBA")

    if p == 0.0 and ov_rgba.size == (target_w, target_h):
        return ov_rgba

    scale = 1.0 - 2.0 * (p / 100.0)
    ow = max(1, round(target_w * scale))
    oh = max(1, round(target_h * scale))
    ov_scaled = ov_rgba.resize((ow, oh), Image.Resampling.LANCZOS)
    overlay_layer = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
    offset_x = (target_w - ow) // 2
    offset_y = (target_h - oh) // 2
    overlay_layer.paste(ov_scaled, (offset_x, offset_y))

    if extend_opaque_border:
        right_x = offset_x + ow
        bottom_y = offset_y + oh
        rem_right = target_w - right_x
        rem_bottom = target_h - bottom_y

        # Clamp-replicate 1px outer border strips into the bleed margin so 4-sided
        # frames stay solid edge-to-edge while their text/logos sit farther inside.
        if offset_y > 0:
            top_strip = ov_scaled.crop((0, 0, ow, 1)).resize(
                (ow, offset_y), Image.Resampling.NEAREST
            )
            overlay_layer.paste(top_strip, (offset_x, 0))
        if rem_bottom > 0:
            bot_strip = ov_scaled.crop((0, oh - 1, ow, oh)).resize(
                (ow, rem_bottom), Image.Resampling.NEAREST
            )
            overlay_layer.paste(bot_strip, (offset_x, bottom_y))
        if offset_x > 0:
            left_strip = ov_scaled.crop((0, 0, 1, oh)).resize(
                (offset_x, oh), Image.Resampling.NEAREST
            )
            overlay_layer.paste(left_strip, (0, offset_y))
        if rem_right > 0:
            right_strip = ov_scaled.crop((ow - 1, 0, ow, oh)).resize(
                (rem_right, oh), Image.Resampling.NEAREST
            )
            overlay_layer.paste(right_strip, (right_x, offset_y))

        if offset_x > 0 and offset_y > 0:
            overlay_layer.paste(ov_scaled.getpixel((0, 0)), (0, 0, offset_x, offset_y))
        if rem_right > 0 and offset_y > 0:
            overlay_layer.paste(
                ov_scaled.getpixel((ow - 1, 0)), (right_x, 0, target_w, offset_y)
            )
        if offset_x > 0 and rem_bottom > 0:
            overlay_layer.paste(
                ov_scaled.getpixel((0, oh - 1)), (0, bottom_y, offset_x, target_h)
            )
        if rem_right > 0 and rem_bottom > 0:
            overlay_layer.paste(
                ov_scaled.getpixel((ow - 1, oh - 1)),
                (right_x, bottom_y, target_w, target_h),
            )

    return overlay_layer


def detect_overlay_photo_window(overlay_layer_rgba: Image.Image) -> Tuple[int, int, int, int]:
    """Detect the inner transparent photo aperture (x0, y0, x1, y1) inside a border overlay.

    Scans inward along each edge across the central 50% span while mean alpha >= 240.
    Falls back to the full canvas (0, 0, W, H) if no sane >=40% window exists.
    """
    rgba = overlay_layer_rgba.convert("RGBA")
    w, h = rgba.size
    if w < 10 or h < 10:
        return (0, 0, w, h)

    raw = rgba.getchannel("A").tobytes()
    cx0 = int(w * 0.25)
    cx1 = max(cx0 + 1, int(w * 0.75))
    cy0 = int(h * 0.25)
    cy1 = max(cy0 + 1, int(h * 0.75))
    span_w = float(cx1 - cx0)
    span_h = float(cy1 - cy0)

    win_y0 = 0
    for y in range(0, h // 2):
        row_start = y * w
        if sum(raw[row_start + cx0 : row_start + cx1]) / span_w >= 240.0:
            win_y0 = y + 1
        else:
            break

    win_y1 = h
    for y in range(h - 1, h // 2 - 1, -1):
        row_start = y * w
        if sum(raw[row_start + cx0 : row_start + cx1]) / span_w >= 240.0:
            win_y1 = y
        else:
            break

    win_x0 = 0
    for x in range(0, w // 2):
        if sum(raw[cy0 * w + x : cy1 * w + x : w]) / span_h >= 240.0:
            win_x0 = x + 1
        else:
            break

    win_x1 = w
    for x in range(w - 1, w // 2 - 1, -1):
        if sum(raw[cy0 * w + x : cy1 * w + x : w]) / span_h >= 240.0:
            win_x1 = x
        else:
            break

    if (win_x1 - win_x0) < w * 0.4 or (win_y1 - win_y0) < h * 0.4:
        return (0, 0, w, h)
    return (win_x0, win_y0, win_x1, win_y1)


def apply_overlay_with_bleed(
    photo_rgb: Image.Image,
    overlay_img: Image.Image,
    bleed_shrink_percent: float = 0.0,
    extend_opaque_border: bool = False,
) -> Image.Image:
    """Alpha-composite an RGBA overlay inset by bleed_shrink_percent per edge.

    The underlying photo_rgb remains 100% full-bleed edge-to-edge so SELPHY CP1500
    borderless overspray (~2.1-2.6% per edge) prints real photograph pixels right off
    the physical paper edge without white/black slivers, while overlay graphics/text
    stay safely inside the 100x148 mm tear-off card boundary.
    """
    target_w, target_h = photo_rgb.size
    overlay_layer = _build_overlay_layer(
        target_w,
        target_h,
        overlay_img,
        bleed_shrink_percent=bleed_shrink_percent,
        extend_opaque_border=extend_opaque_border,
    )
    base_rgba = photo_rgb.convert("RGBA")
    return Image.alpha_composite(base_rgba, overlay_layer).convert("RGB")


def composite_photo_and_overlay(
    oriented_rgb: Image.Image,
    target_w: int,
    target_h: int,
    overlay_img: Optional[Image.Image],
    bleed_shrink_percent: float = 0.0,
    photo_fit: str = "window",
    extend_opaque_border: bool = False,
    tuck_px: int = 4,
) -> Image.Image:
    """Crop/scale oriented_rgb to (target_w, target_h) and composite overlay_img.

    When photo_fit == 'window' and overlay_img has an inset border around a
    transparent aperture, scales oriented_rgb to fit cleanly inside that aperture
    (+ tuck_px edge overlap under the opaque frame) so borders never cover faces.
    """
    base_rgb = center_crop_resize(oriented_rgb, target_w, target_h)
    if overlay_img is None:
        return base_rgb

    mode = str(photo_fit or "window").strip().lower()
    if mode == "cover":
        return apply_overlay_with_bleed(
            base_rgb,
            overlay_img,
            bleed_shrink_percent=bleed_shrink_percent,
            extend_opaque_border=extend_opaque_border,
        )

    overlay_layer = _build_overlay_layer(
        target_w,
        target_h,
        overlay_img,
        bleed_shrink_percent=bleed_shrink_percent,
        extend_opaque_border=extend_opaque_border,
    )
    win_x0, win_y0, win_x1, win_y1 = detect_overlay_photo_window(overlay_layer)
    if (win_x0, win_y0, win_x1, win_y1) != (0, 0, target_w, target_h):
        tuck = max(0, int(tuck_px))
        bx0 = max(0, win_x0 - tuck) if win_x0 > 0 else 0
        by0 = max(0, win_y0 - tuck) if win_y0 > 0 else 0
        bx1 = min(target_w, win_x1 + tuck) if win_x1 < target_w else target_w
        by1 = min(target_h, win_y1 + tuck) if win_y1 < target_h else target_h
        if (bx1 - bx0) > 10 and (by1 - by0) > 10:
            window_rgb = center_crop_resize(oriented_rgb, bx1 - bx0, by1 - by0)
            base_rgb.paste(window_rgb, (bx0, by0))

    return Image.alpha_composite(base_rgb.convert("RGBA"), overlay_layer).convert("RGB")


def _resolve_path(raw_path: Any, fallback_rel: str) -> Path:
    if raw_path is None or str(raw_path).strip() == "":
        p = Path(fallback_rel)
    elif isinstance(raw_path, Path):
        p = raw_path
    else:
        p = Path(os.path.expanduser(os.path.expandvars(str(raw_path))))
    return p if p.is_absolute() else (PROJECT_ROOT / p)


def _resolve_optional_overlay_path(raw_path: Any) -> Optional[Path]:
    if raw_path is None or str(raw_path).strip() == "":
        return None
    p = (
        raw_path
        if isinstance(raw_path, Path)
        else Path(os.path.expanduser(os.path.expandvars(str(raw_path))))
    )
    return p if p.is_absolute() else (PROJECT_ROOT / p)


def _resolve_portrait_bleed_shrink(active_cfg: Any) -> float:
    """Resolve portrait bleed_shrink_percent, falling back cleanly to landscape bleed."""
    raw_portrait = getattr(active_cfg, "bleed_shrink_percent_portrait", None)
    if raw_portrait is None:
        comp_dict = getattr(active_cfg, "compositor_config", None)
        if isinstance(comp_dict, dict):
            raw_portrait = comp_dict.get("bleed_shrink_percent_portrait")
    if raw_portrait is not None and str(raw_portrait).strip() != "":
        try:
            return clamp_bleed_shrink_percent(float(raw_portrait))
        except (TypeError, ValueError):
            pass
    return clamp_bleed_shrink_percent(getattr(active_cfg, "bleed_shrink_percent", 0.0))


def _probe_single_overlay(
    ov_path: Optional[Path],
    expected_orientation: str,
) -> Tuple[Dict[str, Any], Optional[str]]:
    """Inspect overlay file existence, dimensions, transparency, and aspect (mtime-cached)."""
    if ov_path is None:
        info = {
            "path": "",
            "exists": False,
            "width": None,
            "height": None,
            "orientation_ok": False,
            "transparent_window_ok": False,
            "aspect_ok": False,
        }
        return info, f"No {expected_orientation} overlay path configured."

    resolved_str = str(ov_path)
    try:
        st = ov_path.stat()
    except OSError:
        info = {
            "path": resolved_str,
            "exists": False,
            "width": None,
            "height": None,
            "orientation_ok": False,
            "transparent_window_ok": False,
            "aspect_ok": False,
        }
        return (
            info,
            f"Missing {expected_orientation} overlay '{ov_path.name}' "
            f"(run 'python build_overlays.py' or place a {expected_orientation} RGBA PNG at {resolved_str}).",
        )

    cache_key = f"{expected_orientation}:{resolved_str}"
    with _STATUS_CACHE_LOCK:
        cached = _OVERLAY_PROBE_CACHE.get(cache_key)
        if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return dict(cached[2]), cached[3]

    try:
        with Image.open(ov_path) as im:
            im.load()
            w, h = int(im.width), int(im.height)
            orient_ok, transparent_ok, aspect_ok, detail_warn = (
                inspect_overlay_transparency_and_aspect(im, expected_orientation)
            )
    except Exception as exc:
        info = {
            "path": resolved_str,
            "exists": True,
            "width": None,
            "height": None,
            "orientation_ok": False,
            "transparent_window_ok": False,
            "aspect_ok": False,
        }
        warn = f"Unreadable {expected_orientation} overlay '{ov_path.name}': {exc}"
        with _STATUS_CACHE_LOCK:
            _OVERLAY_PROBE_CACHE[cache_key] = (st.st_mtime_ns, st.st_size, dict(info), warn)
        return info, warn

    info = {
        "path": resolved_str,
        "exists": True,
        "width": w,
        "height": h,
        "orientation_ok": orient_ok,
        "transparent_window_ok": transparent_ok,
        "aspect_ok": aspect_ok,
    }
    warn = (
        f"Invalid {expected_orientation} overlay '{ov_path.name}': {detail_warn}"
        if detail_warn
        else None
    )

    with _STATUS_CACHE_LOCK:
        _OVERLAY_PROBE_CACHE[cache_key] = (st.st_mtime_ns, st.st_size, dict(info), warn)
    return info, warn


def get_overlay_status(cfg: Optional[Any] = None) -> Dict[str, Any]:
    """Return landscape & portrait overlay health and orientation warnings for HUD state."""
    active_cfg = cfg if cfg is not None else default_config
    land_path = _resolve_optional_overlay_path(
        getattr(active_cfg, "overlay_path", "assets/overlay.png")
    )
    port_path = _resolve_optional_overlay_path(
        getattr(active_cfg, "overlay_portrait_path", "assets/overlay_portrait.png")
    )

    land_info, land_warn = _probe_single_overlay(land_path, "landscape")
    port_info, port_warn = _probe_single_overlay(port_path, "portrait")

    warnings: List[str] = []
    if land_warn:
        warnings.append(land_warn)
    if port_warn:
        warnings.append(port_warn)

    return {
        "landscape": land_info,
        "portrait": port_info,
        "warnings": warnings,
    }


def _atomic_write_bytes(dest_path: Path, payload: bytes) -> None:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tid = threading.get_ident()
    tmp_path = dest_path.parent / f".{dest_path.name}.tmp.{os.getpid()}.{tid}.{uuid.uuid4().hex[:6]}"
    try:
        with open(tmp_path, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, dest_path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def _atomic_save_jpeg(dest_path: Path, img_rgb: Image.Image, quality: int, dpi: int) -> None:
    buf = io.BytesIO()
    img_rgb.convert("RGB").save(
        buf,
        format="JPEG",
        quality=max(1, min(100, int(quality))),
        subsampling=0,  # 4:4:4 chroma keeps fine metallic/colored overlay edges razor-sharp
        dpi=(int(dpi), int(dpi)),
        optimize=True,
    )
    _atomic_write_bytes(dest_path, buf.getvalue())


def process_keeper_bytes(
    raw_bytes: bytes,
    original_filename: str,
    job_number: int,
    cfg: Optional[Any] = None,
    skip_framing: bool = False,
) -> CompositeResult:
    """Decode, orient, crop/overlay (unless skip_framing=True), and atomically persist JPEGs."""
    if not raw_bytes:
        raise ValueError("Cannot process empty image payload.")

    active_cfg = cfg if cfg is not None else default_config

    # Decode and verify image completely in memory before writing anything to disk.
    try:
        with Image.open(io.BytesIO(raw_bytes)) as src_img:
            src_img.load()
            oriented_rgb = ImageOps.exif_transpose(src_img).convert("RGB")
    except Exception as exc:
        raise ValueError(f"Invalid or unreadable image data for '{original_filename}': {exc}") from exc

    orientation = "landscape" if oriented_rgb.width >= oriented_rgb.height else "portrait"
    filename = build_canonical_filename(job_number, original_filename)
    originals_dir = _resolve_path(getattr(active_cfg, "originals_dir", None), "shoot_folders/originals")
    original_dest = originals_dir / filename

    # Roaming / candid unframed bypass: preserve full sensor pixels & aspect ratio untouched.
    if skip_framing:
        _atomic_write_bytes(original_dest, raw_bytes)
        resolved_orig = str(original_dest.resolve())
        return CompositeResult(
            job_number=int(job_number),
            filename=filename,
            original_path=resolved_orig,
            framed_path=resolved_orig,
            orientation=orientation,
            width=int(oriented_rgb.width),
            height=int(oriented_rgb.height),
            overlay_applied=False,
            bleed_shrink_percent=0.0,
        )

    cfg_w = int(getattr(active_cfg, "output_width", 1800))
    cfg_h = int(getattr(active_cfg, "output_height", 1200))
    long_edge = max(cfg_w, cfg_h)
    short_edge = min(cfg_w, cfg_h)

    if orientation == "landscape":
        target_w, target_h = long_edge, short_edge
        raw_ov = getattr(active_cfg, "overlay_path", "assets/overlay.png")
        bleed_shrink = clamp_bleed_shrink_percent(getattr(active_cfg, "bleed_shrink_percent", 0.0))
    else:
        target_w, target_h = short_edge, long_edge
        raw_ov = getattr(active_cfg, "overlay_portrait_path", "assets/overlay_portrait.png")
        bleed_shrink = _resolve_portrait_bleed_shrink(active_cfg)

    dpi = int(getattr(active_cfg, "dpi", 300))
    jpeg_quality = int(getattr(active_cfg, "jpeg_quality", 95))
    photo_fit = str(getattr(active_cfg, "photo_fit", "window") or "window").strip().lower()
    if photo_fit not in ("window", "cover"):
        photo_fit = "window"

    overlay_applied = False
    framed_rgb: Optional[Image.Image] = None
    ov_path = _resolve_optional_overlay_path(raw_ov)
    if ov_path is not None and ov_path.is_file():
        try:
            with Image.open(ov_path) as ov_src:
                ov_src.load()
                orient_ok, transparent_ok, aspect_ok, detail_warn = (
                    inspect_overlay_transparency_and_aspect(ov_src, orientation)
                )
                if not orient_ok:
                    logger.warning(
                        "Skipping %s overlay '%s' (%dx%d): %s",
                        orientation,
                        ov_path,
                        ov_src.width,
                        ov_src.height,
                        detail_warn,
                    )
                elif not transparent_ok:
                    logger.warning(
                        "Skipping %s overlay '%s' (%dx%d) so guests are not covered by an opaque background: %s",
                        orientation,
                        ov_path,
                        ov_src.width,
                        ov_src.height,
                        detail_warn,
                    )
                else:
                    if not aspect_ok and detail_warn:
                        logger.warning(
                            "Applying %s overlay '%s' with non-standard aspect ratio: %s",
                            orientation,
                            ov_path,
                            detail_warn,
                        )
                    framed_rgb = composite_photo_and_overlay(
                        oriented_rgb,
                        target_w,
                        target_h,
                        ov_src,
                        bleed_shrink_percent=bleed_shrink,
                        photo_fit=photo_fit,
                        extend_opaque_border=(bleed_shrink > 0.0),
                    )
                    overlay_applied = True
        except Exception as exc:
            logger.warning("Failed to apply %s overlay '%s'; continuing without overlay: %s", orientation, ov_path, exc)
    elif ov_path is not None:
        logger.warning(
            "Configured %s overlay '%s' not found; saving clean full-bleed 4x6 photo.",
            orientation,
            ov_path,
        )

    if framed_rgb is None:
        framed_rgb = center_crop_resize(oriented_rgb, target_w, target_h)

    framed_dir = _resolve_path(getattr(active_cfg, "framed_dir", None), "shoot_folders/framed")
    framed_dest = framed_dir / filename

    _atomic_write_bytes(original_dest, raw_bytes)
    _atomic_save_jpeg(framed_dest, framed_rgb, quality=jpeg_quality, dpi=dpi)

    return CompositeResult(
        job_number=int(job_number),
        filename=filename,
        original_path=str(original_dest.resolve()),
        framed_path=str(framed_dest.resolve()),
        orientation=orientation,
        width=target_w,
        height=target_h,
        overlay_applied=overlay_applied,
        bleed_shrink_percent=bleed_shrink,
    )


# Alias for callers expecting compositor.process_keeper(...)
process_keeper = process_keeper_bytes


def process_keeper_file(
    source_path: str | Path,
    job_number: int,
    cfg: Optional[Any] = None,
    skip_framing: bool = False,
) -> CompositeResult:
    """Convenience wrapper that reads bytes from an existing file path."""
    path_obj = Path(source_path)
    raw_bytes = path_obj.read_bytes()
    return process_keeper_bytes(
        raw_bytes=raw_bytes,
        original_filename=path_obj.name,
        job_number=job_number,
        cfg=cfg,
        skip_framing=skip_framing,
    )
