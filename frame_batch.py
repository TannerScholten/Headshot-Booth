"""Standalone post-event batch framer & sequential Zenfolio gallery uploader.

Reads a folder of culled/edited JPEGs from Adobe Lightroom Classic (or mixed
Lightroom exports + shoot_folders/originals fallback frames), sorts chronologically
by EXIF DateTimeOriginal + camera filename, deduplicates duplicate camera stems,
frames both horizontal (1800x1200) and vertical (1200x1800) images using
src/compositor.py (`photo_fit='window'` by default so borders never chop faces),
and outputs:
  - <output>/gallery/{prefix}_{001..N}.jpg      (web/Zenfolio clean masters)
  - <output>/print_safe/{001..N}_{stem}.jpg     (optional bleed-inset prints for SELPHY)
  - <output>/manifest.csv                       (sequence <-> camera stem audit log)

Optionally uploads (or replaces + uploads) to the configured Zenfolio gallery
without touching data/booth.db or shoot_folders/.

Usage:
    python frame_batch.py --input "C:\\path\\to\\Culled" --output "C:\\path\\to\\Framed"
    python frame_batch.py --input "..." --output "..." --replace-zenfolio --dry-run
    python frame_batch.py --input "..." --output "..." --replace-zenfolio
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
import logging
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageOps

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.compositor import (  # noqa: E402
    _atomic_save_jpeg,
    clamp_bleed_shrink_percent,
    composite_photo_and_overlay,
    inspect_overlay_transparency_and_aspect,
    sanitize_stem,
)
from src.config import Config, config as default_config  # noqa: E402
from src.zenfolio_client import ZenfolioClient  # noqa: E402

logger = logging.getLogger("party_booth.frame_batch")

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}
_LEADING_JOB_PREFIX_RE = re.compile(r"^\d{4}_(.+)$")
_NATURAL_SPLIT_RE = re.compile(r"(\d+)")


@dataclass(frozen=True)
class SourceCandidate:
    path: Path
    camera_stem: str
    dedupe_key: str
    exif_datetime: str
    orientation: str
    mtime: float
    size: int
    has_job_prefix: bool


def normalize_camera_stem(raw_stem: str) -> Tuple[str, bool]:
    """Strip leading '0026_' booth job prefixes so duplicate camera stems deduplicate cleanly."""
    clean = sanitize_stem(f"{raw_stem}.jpg")
    m = _LEADING_JOB_PREFIX_RE.match(clean)
    if m:
        return m.group(1), True
    return clean, False


def _natural_key(text: str) -> Tuple[Tuple[int, Any], ...]:
    parts = _NATURAL_SPLIT_RE.split(text.lower())
    key: List[Tuple[int, Any]] = []
    for part in parts:
        if not part:
            continue
        if part.isdigit():
            key.append((0, int(part)))
        else:
            key.append((1, part))
    return tuple(key)


def _read_exif_datetime_and_orientation(path: Path) -> Tuple[str, str]:
    """Read EXIF DateTimeOriginal (or DateTime) and post-transpose orientation."""
    with Image.open(path) as img:
        exif = img.getexif()
        dt_raw: Any = None
        if exif:
            try:
                exif_ifd = exif.get_ifd(0x8769)
            except Exception:
                exif_ifd = {}
            if isinstance(exif_ifd, dict):
                dt_raw = exif_ifd.get(36867) or exif_ifd.get(36868)
            if not dt_raw:
                dt_raw = exif.get(36867) or exif.get(306)

        if isinstance(dt_raw, bytes):
            dt_str = dt_raw.decode("utf-8", errors="ignore").strip().strip("\x00")
        else:
            dt_str = str(dt_raw or "").strip().strip("\x00")

        transposed = ImageOps.exif_transpose(img)
        orientation = "landscape" if transposed.width >= transposed.height else "portrait"
        return dt_str, orientation


def discover_and_prepare_sources(
    input_dir: Path,
    dedupe: bool = True,
) -> Tuple[List[SourceCandidate], List[Tuple[Path, Path]]]:
    """Collect images in input_dir, optionally dedupe by camera stem, and sort chronologically."""
    if not input_dir.is_dir():
        raise FileNotFoundError(f"Input directory not found: {input_dir}")

    raw_candidates: List[SourceCandidate] = []
    for entry in sorted(input_dir.iterdir()):
        if not entry.is_file() or entry.name.startswith("."):
            continue
        if entry.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue
        st = entry.stat()
        cam_stem, has_prefix = normalize_camera_stem(entry.stem)
        exif_dt, orientation = _read_exif_datetime_and_orientation(entry)
        raw_candidates.append(
            SourceCandidate(
                path=entry,
                camera_stem=cam_stem,
                dedupe_key=cam_stem.upper(),
                exif_datetime=exif_dt,
                orientation=orientation,
                mtime=st.st_mtime,
                size=st.st_size,
                has_job_prefix=has_prefix,
            )
        )

    skipped_duplicates: List[Tuple[Path, Path]] = []
    if dedupe:
        chosen_by_key: Dict[str, SourceCandidate] = {}
        for cand in raw_candidates:
            existing = chosen_by_key.get(cand.dedupe_key)
            if existing is None:
                chosen_by_key[cand.dedupe_key] = cand
                continue
            # Prefer clean Lightroom export (non-prefixed) over 00xx_ fallback, then newest/largest
            cand_score = (0 if cand.has_job_prefix else 1, cand.mtime, cand.size)
            prev_score = (0 if existing.has_job_prefix else 1, existing.mtime, existing.size)
            if cand_score > prev_score:
                skipped_duplicates.append((existing.path, cand.path))
                chosen_by_key[cand.dedupe_key] = cand
            else:
                skipped_duplicates.append((cand.path, existing.path))
        selected = list(chosen_by_key.values())
    else:
        selected = raw_candidates

    selected.sort(
        key=lambda c: (
            0 if c.exif_datetime else 1,
            c.exif_datetime,
            _natural_key(c.camera_stem),
            _natural_key(c.path.name),
        )
    )
    return selected, skipped_duplicates


def _load_validated_overlay(path: Path, expected_orientation: str) -> Image.Image:
    if not path.is_file():
        raise FileNotFoundError(f"Missing {expected_orientation} overlay: {path}")
    with Image.open(path) as im:
        im.load()
        orient_ok, transparent_ok, _, warn = inspect_overlay_transparency_and_aspect(
            im, expected_orientation
        )
        if not orient_ok or not transparent_ok:
            raise ValueError(
                f"Invalid {expected_orientation} overlay '{path}': {warn}"
            )
        return im.convert("RGBA")


def run_batch(
    input_dir: Path,
    output_dir: Path,
    prefix: str,
    start_number: int = 1,
    fit_mode: str = "window",
    dedupe: bool = True,
    print_safe: bool = True,
    print_bleed_inset: float = 1.2,
    overlay_path: Optional[Path] = None,
    overlay_portrait_path: Optional[Path] = None,
    upload_zenfolio: bool = False,
    replace_zenfolio: bool = False,
    dry_run: bool = False,
    cfg: Optional[Config] = None,
    client: Optional[ZenfolioClient] = None,
) -> Dict[str, Any]:
    active_cfg = cfg if cfg is not None else default_config
    clean_prefix = sanitize_stem(f"{prefix}.jpg")
    if clean_prefix == "keeper" and (prefix or "").strip().lower() != "keeper":
        clean_prefix = active_cfg.zenfolio_upload_filename_prefix

    candidates, skipped_dups = discover_and_prepare_sources(input_dir, dedupe=dedupe)
    for dup_path, kept_path in skipped_dups:
        print(f"[DEDUPE] Skipping {dup_path.name} (kept {kept_path.name})")

    if not candidates:
        raise ValueError(f"No supported images found in {input_dir}")

    land_ov_path = overlay_path or active_cfg.overlay_path
    port_ov_path = overlay_portrait_path or active_cfg.overlay_portrait_path
    land_overlay = _load_validated_overlay(land_ov_path, "landscape")
    port_overlay = _load_validated_overlay(port_ov_path, "portrait")

    long_edge = max(active_cfg.output_width, active_cfg.output_height)
    short_edge = min(active_cfg.output_width, active_cfg.output_height)
    dpi = active_cfg.dpi
    quality = active_cfg.jpeg_quality
    inset = clamp_bleed_shrink_percent(print_bleed_inset)

    gallery_dir = output_dir / "gallery"
    print_safe_dir = output_dir / "print_safe"
    manifest_rows: List[Dict[str, Any]] = []
    planned_gallery_files: List[Path] = []

    if not dry_run:
        gallery_dir.mkdir(parents=True, exist_ok=True)
        if print_safe:
            print_safe_dir.mkdir(parents=True, exist_ok=True)

    for offset, cand in enumerate(candidates):
        seq = int(start_number) + offset
        seq_str = f"{seq:03d}"
        gal_name = f"{clean_prefix}_{seq_str}.jpg"
        gal_dest = gallery_dir / gal_name
        ps_name = f"{seq_str}_{cand.camera_stem}.jpg" if print_safe else ""
        ps_dest = (print_safe_dir / ps_name) if print_safe else None
        planned_gallery_files.append(gal_dest)

        if cand.orientation == "landscape":
            target_w, target_h = long_edge, short_edge
            ov_img = land_overlay
        else:
            target_w, target_h = short_edge, long_edge
            ov_img = port_overlay

        print(
            f"  [{seq_str}/{start_number + len(candidates) - 1:03d}] "
            f"{cand.path.name} ({cand.orientation}, exif={cand.exif_datetime or 'none'}) -> {gal_name}"
        )

        if not dry_run:
            with Image.open(cand.path) as src_im:
                src_im.load()
                oriented_rgb = ImageOps.exif_transpose(src_im).convert("RGB")

            gal_img = composite_photo_and_overlay(
                oriented_rgb,
                target_w,
                target_h,
                ov_img,
                bleed_shrink_percent=0.0,
                photo_fit=fit_mode,
                extend_opaque_border=False,
            )
            _atomic_save_jpeg(gal_dest, gal_img, quality=quality, dpi=dpi)

            if print_safe and ps_dest is not None:
                ps_img = composite_photo_and_overlay(
                    oriented_rgb,
                    target_w,
                    target_h,
                    ov_img,
                    bleed_shrink_percent=inset,
                    photo_fit=fit_mode,
                    extend_opaque_border=(inset > 0.0),
                )
                _atomic_save_jpeg(ps_dest, ps_img, quality=quality, dpi=dpi)

        manifest_rows.append(
            {
                "sequence": seq_str,
                "gallery_filename": gal_name,
                "print_safe_filename": ps_name,
                "source_filename": cand.path.name,
                "camera_stem": cand.camera_stem,
                "orientation": cand.orientation,
                "exif_datetime": cand.exif_datetime,
            }
        )

    manifest_path = output_dir / "manifest.csv"
    if not dry_run:
        output_dir.mkdir(parents=True, exist_ok=True)
        with open(manifest_path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(
                fh,
                fieldnames=[
                    "sequence",
                    "gallery_filename",
                    "print_safe_filename",
                    "source_filename",
                    "camera_stem",
                    "orientation",
                    "exif_datetime",
                ],
            )
            writer.writeheader()
            writer.writerows(manifest_rows)

    deleted_count = 0
    uploaded_ids: List[int] = []
    if upload_zenfolio or replace_zenfolio:
        zf_client = client or ZenfolioClient(
            username=active_cfg.zenfolio_username,
            password=active_cfg.zenfolio_password,
            gallery_url=active_cfg.zenfolio_gallery_url,
            gallery_id=active_cfg.zenfolio_gallery_id,
        )
        if not zf_client.is_configured():
            raise RuntimeError(
                "Zenfolio credentials are not configured (.env or config.json)."
            )
        zf_client.authenticate()
        target = zf_client.resolve_target_gallery(force_refresh=True)

        existing_photos: List[Dict[str, Any]] = []
        if replace_zenfolio:
            full_ps = zf_client._call(
                "LoadPhotoSet", [int(target.gallery_id), "Level1", True]
            )
            if isinstance(full_ps, dict):
                existing_photos = list(full_ps.get("Photos") or [])

        if dry_run:
            if replace_zenfolio:
                print(
                    f"[DRY RUN] Would delete {len(existing_photos)} existing Zenfolio photo(s) from '{target.title}' (ID {target.gallery_id})."
                )
            print(
                f"[DRY RUN] Would upload {len(planned_gallery_files)} framed photo(s) to {target.page_url or active_cfg.zenfolio_public_gallery_url}."
            )
        else:
            if replace_zenfolio and existing_photos:
                print(
                    f"Clearing {len(existing_photos)} existing photo(s) from Zenfolio gallery '{target.title}'..."
                )
                for ph in existing_photos:
                    pid = ph.get("Id")
                    if pid is not None:
                        zf_client.delete_photo(int(pid))
                        deleted_count += 1

            print(
                f"Uploading {len(planned_gallery_files)} sequential photo(s) to '{target.title}'..."
            )
            for idx, gal_file in enumerate(planned_gallery_files, 1):
                new_id = zf_client.upload_photo(
                    gal_file,
                    filename=gal_file.name,
                    upload_url=target.upload_url,
                )
                uploaded_ids.append(int(new_id))
                print(f"  [{idx}/{len(planned_gallery_files)}] Uploaded {gal_file.name} -> {new_id}")

    return {
        "count": len(manifest_rows),
        "skipped_duplicates": len(skipped_dups),
        "manifest_path": str(manifest_path),
        "gallery_dir": str(gallery_dir),
        "print_safe_dir": str(print_safe_dir) if print_safe else None,
        "deleted_count": deleted_count,
        "uploaded_count": len(uploaded_ids),
        "uploaded_ids": uploaded_ids,
        "rows": manifest_rows,
        "dry_run": dry_run,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(
        description="Batch-frame culled Lightroom JPEGs (3:2 / 2:3 @ 300 DPI) and optionally upload sequentially to Zenfolio."
    )
    parser.add_argument("--input", required=True, help="Directory of exported/culled source images.")
    parser.add_argument("--output", required=True, help="Destination directory for gallery/, print_safe/, and manifest.csv.")
    parser.add_argument(
        "--prefix",
        default=default_config.zenfolio_upload_filename_prefix,
        help="Sequential gallery filename prefix (default from config: Plaid_Holiday_Party).",
    )
    parser.add_argument("--start-number", type=int, default=1, help="Starting sequence number (default: 1).")
    parser.add_argument(
        "--fit",
        choices=("window", "cover"),
        default="window",
        help="Photo scaling mode: 'window' fits inside opaque border aperture, 'cover' bleeds full-frame under overlay.",
    )
    parser.add_argument(
        "--dedupe",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Deduplicate repeated camera stems across booth exports (default: enabled).",
    )
    parser.add_argument(
        "--print-safe",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Also generate <output>/print_safe/ JPEGs with border bleed inset for SELPHY CP1500 (default: enabled).",
    )
    parser.add_argument(
        "--print-bleed-inset",
        type=float,
        default=1.2,
        help="Bleed inset percent (0.0..3.0) used for print_safe/ with opaque edge extension (default: 1.2).",
    )
    parser.add_argument("--overlay", default=None, help="Optional custom landscape overlay PNG path.")
    parser.add_argument("--overlay-portrait", default=None, help="Optional custom portrait overlay PNG path.")
    parser.add_argument("--config", default=None, help="Optional path to config.json.")
    parser.add_argument("--upload-zenfolio", action="store_true", help="Upload <output>/gallery/*.jpg sequentially to Zenfolio.")
    parser.add_argument("--replace-zenfolio", action="store_true", help="Delete existing photos in target Zenfolio gallery first, then upload clean gallery/*.jpg.")
    parser.add_argument("--dry-run", action="store_true", help="Preview sort order, filenames, and Zenfolio actions without writing files or modifying Zenfolio.")
    args = parser.parse_args(argv)

    cfg = Config(Path(args.config)) if args.config else default_config
    print(f"Party Print Booth Batch Framer ({args.fit} fit, start={args.start_number:03d})")
    res = run_batch(
        input_dir=Path(args.input),
        output_dir=Path(args.output),
        prefix=args.prefix,
        start_number=args.start_number,
        fit_mode=args.fit,
        dedupe=bool(args.dedupe),
        print_safe=bool(args.print_safe),
        print_bleed_inset=float(args.print_bleed_inset),
        overlay_path=Path(args.overlay) if args.overlay else None,
        overlay_portrait_path=Path(args.overlay_portrait) if args.overlay_portrait else None,
        upload_zenfolio=bool(args.upload_zenfolio),
        replace_zenfolio=bool(args.replace_zenfolio),
        dry_run=bool(args.dry_run),
        cfg=cfg,
    )
    print(
        f"Done: {res['count']} image(s) processed (skipped {res['skipped_duplicates']} duplicate(s)); "
        f"deleted={res['deleted_count']}, uploaded={res['uploaded_count']}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
