"""
Mock Shoot Simulator for Party Print Booth
Generates realistic 3:2 landscape (and optional 2:3 portrait) sample JPEGs
with Pillow and POSTs them as multipart uploads to /api/ingest-keeper.
"""

import argparse
import io
import sys
import time
from datetime import datetime
from typing import Tuple

import requests
from PIL import Image, ImageDraw, ImageFont

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


PALETTES = [
    ((22, 34, 62), (212, 175, 55), (245, 240, 225)),
    ((58, 22, 36), (235, 198, 120), (252, 246, 238)),
    ((18, 52, 45), (225, 188, 102), (244, 249, 246)),
    ((42, 30, 68), (240, 200, 110), (248, 245, 255)),
]


def _load_font(size: int):
    for candidate in ("arial.ttf", "segoeui.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default()


def build_sample_jpeg(index: int, portrait: bool = False) -> Tuple[bytes, int, int]:
    """Generate a high-resolution 3:2 or 2:3 JPEG in memory."""
    width, height = (1600, 2400) if portrait else (2400, 1600)
    bg_color, accent_color, text_color = PALETTES[(index - 1) % len(PALETTES)]

    img = Image.new("RGB", (width, height), bg_color)
    draw = ImageDraw.Draw(img)

    cx, cy = width // 2, height // 2
    for step, radius in enumerate((520, 380, 240), start=1):
        shade = tuple(min(255, c + step * 14) for c in bg_color)
        draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=shade)

    head_r = min(width, height) // 7
    draw.ellipse((cx - head_r, cy - head_r - 120, cx + head_r, cy + head_r - 120), fill=accent_color)
    draw.pieslice(
        (cx - head_r * 2, cy + 40, cx + head_r * 2, cy + head_r * 4),
        180,
        360,
        fill=accent_color,
    )

    margin = 40
    draw.rectangle((margin, margin, width - margin, height - margin), outline=accent_color, width=6)

    font_lg = _load_font(96)
    font_sm = _load_font(48)
    orient_label = "PORTRAIT 2:3" if portrait else "LANDSCAPE 3:2"
    title = f"TEST KEEPER #{index:02d}"
    subtitle = f"{orient_label}  |  {datetime.now().strftime('%H:%M:%S')}"

    draw.text((cx, int(height * 0.14)), title, fill=text_color, font=font_lg, anchor="mm")
    draw.text((cx, int(height * 0.86)), subtitle, fill=text_color, font=font_sm, anchor="mm")

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=95, subsampling=0)
    return buf.getvalue(), width, height


def main() -> int:
    parser = argparse.ArgumentParser(description="Simulate Lightroom exports to Party Print Booth.")
    parser.add_argument("--url", default="http://localhost:8000", help="Base booth server URL")
    parser.add_argument("--count", type=int, default=1, help="Number of keepers to send")
    parser.add_argument("--portrait", action="store_true", help="Send portrait (2:3) images")
    parser.add_argument("--mixed", action="store_true", help="Alternate landscape and portrait images")
    parser.add_argument(
        "--group-burst",
        type=int,
        default=0,
        metavar="N",
        help="Simulate a group burst of N mixed landscape/portrait keepers sharing one label",
    )
    parser.add_argument(
        "--digital-only",
        action="store_true",
        help="Send export_mode=digital_only (0 prints, direct Zenfolio upload)",
    )
    parser.add_argument("--label", default="", help="Optional group label")
    parser.add_argument("--confirm", type=int, choices=range(0, 7), default=None, help="Auto-confirm 0-6 copies")
    parser.add_argument("--delay", type=float, default=0.4, help="Delay in seconds between uploads")
    args = parser.parse_args()

    total_count = args.group_burst if args.group_burst > 0 else args.count
    is_burst = args.group_burst > 0
    mixed_mode = args.mixed or is_burst
    export_mode = "digital_only" if args.digital_only else "hud_review"
    group_label = args.label or ("Group Burst" if is_burst else "")

    base_url = args.url.rstrip("/")
    ingest_url = f"{base_url}/api/ingest-keeper"

    for i in range(1, total_count + 1):
        is_portrait = args.portrait or (mixed_mode and i % 2 == 0)
        jpeg_bytes, w, h = build_sample_jpeg(i, portrait=is_portrait)
        filename = f"MOCK_{'PORT' if is_portrait else 'LAND'}_{i:03d}.jpg"

        data = {"export_mode": export_mode}
        if group_label:
            data["label"] = group_label if is_burst else (f"{group_label} #{i}" if total_count > 1 else group_label)

        try:
            resp = requests.post(
                ingest_url,
                files={"file": (filename, jpeg_bytes, "image/jpeg")},
                data=data,
                timeout=15,
            )
            resp.raise_for_status()
            payload = resp.json()
            job_id = payload["job_id"]
            job_number = payload["job_number"]
            mode_note = " [digital_only]" if export_mode == "digital_only" else ""
            print(f"[{i}/{total_count}] Ingested {filename} ({w}x{h}) -> Job #{job_number:04d} (id={job_id}){mode_note}")

            if args.confirm is not None and export_mode != "digital_only":
                c_resp = requests.post(
                    f"{base_url}/api/jobs/{job_id}/confirm",
                    json={"copies": args.confirm, "label": data.get("label")},
                    timeout=10,
                )
                c_resp.raise_for_status()
                print(f"    Confirmed {args.confirm} cop{'y' if args.confirm == 1 else 'ies'}")
        except requests.RequestException as exc:
            print(f"[{i}/{total_count}] ERROR posting to {ingest_url}: {exc}")
            return 1

        if i < total_count and args.delay > 0:
            time.sleep(args.delay)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
