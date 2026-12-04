"""
Standalone Zenfolio API 1.8 Connectivity & Upload Verification Utility.

Usage:
    python test_zenfolio.py
    python test_zenfolio.py --upload-test --cleanup
    python test_zenfolio.py --config config.json --gallery-url https://www.tannereli.com/plaid26

Credentials can be provided via environment variables / `.env`
(`ZENFOLIO_USERNAME` and `ZENFOLIO_PASSWORD`), `config.json`, or CLI flags.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config import Config  # noqa: E402
from src.zenfolio_client import (  # noqa: E402
    ZenfolioAuthError,
    ZenfolioClient,
    ZenfolioError,
)


def _mask_upload_url(upload_url: str) -> str:
    parts = urlsplit(upload_url)
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


def _create_test_jpeg(dest: Path) -> None:
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:
        raise RuntimeError(
            "Pillow is required for --upload-test (pip install Pillow)"
        ) from exc

    img = Image.new("RGB", (600, 400), color=(22, 32, 48))
    draw = ImageDraw.Draw(img)
    draw.rectangle([16, 16, 583, 383], outline=(212, 175, 55), width=4)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    draw.text((40, 150), "Party Print Booth - Zenfolio API 1.8 Test", fill=(245, 245, 245))
    draw.text((40, 200), f"Timestamp: {stamp}", fill=(212, 175, 55))
    img.save(dest, format="JPEG", quality=92, dpi=(300, 300))


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Verify Zenfolio API 1.8 authentication, gallery resolution, and optional JPEG upload. "
            "Reads credentials from .env (ZENFOLIO_USERNAME / ZENFOLIO_PASSWORD), config.json, or CLI flags."
        )
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to config.json (defaults to repo config.json)",
    )
    parser.add_argument(
        "--username",
        type=str,
        default=None,
        help="Override Zenfolio username (defaults to .env ZENFOLIO_USERNAME or config.json)",
    )
    parser.add_argument(
        "--password",
        type=str,
        default=None,
        help="Override Zenfolio password (defaults to .env ZENFOLIO_PASSWORD or config.json)",
    )
    parser.add_argument(
        "--gallery-url",
        type=str,
        default=None,
        help="Override Zenfolio gallery URL (e.g. https://www.tannereli.com/plaid26)",
    )
    parser.add_argument(
        "--gallery-id",
        type=str,
        default=None,
        help="Override Zenfolio numeric gallery ID (e.g. 143105713)",
    )
    parser.add_argument(
        "--upload-test",
        action="store_true",
        help="Generate and upload a small test JPEG to verify the binary UploadUrl flow",
    )
    parser.add_argument(
        "--cleanup",
        action="store_true",
        help="Used with --upload-test: delete the uploaded test photo immediately via DeletePhoto",
    )
    args = parser.parse_args(argv)

    cfg = Config(args.config) if args.config else Config()
    zf_cfg = cfg.zenfolio_config

    cfg_username = (
        cfg.zenfolio_username
        if hasattr(cfg, "zenfolio_username")
        else str(zf_cfg.get("username", "") or "")
    )
    cfg_password = (
        cfg.zenfolio_password
        if hasattr(cfg, "zenfolio_password")
        else str(zf_cfg.get("password", "") or "")
    )
    username = args.username if args.username is not None else cfg_username
    password = args.password if args.password is not None else cfg_password
    gallery_url = (
        args.gallery_url if args.gallery_url is not None else zf_cfg.get("gallery_url", "")
    )
    gallery_id = (
        args.gallery_id if args.gallery_id is not None else zf_cfg.get("gallery_id")
    )

    client = ZenfolioClient(
        username=username,
        password=password,
        gallery_url=gallery_url,
        gallery_id=gallery_id,
    )

    public_url_preview = ZenfolioClient.derive_public_gallery_url(
        configured_url=gallery_url,
        configured_public_url=str(zf_cfg.get("public_gallery_url", "") or ""),
    )

    print("=== Party Print Booth: Zenfolio API 1.8 Diagnostic ===")
    print(f"Configured URL : {gallery_url or '(none)'}")
    print(f"Public QR URL  : {public_url_preview or '(none)'}")
    print(f"Configured ID  : {gallery_id or '(auto-detect from URL)'}")

    if not client.is_configured():
        print(
            "\n[NOT CONFIGURED] Set ZENFOLIO_USERNAME and ZENFOLIO_PASSWORD in .env "
            "(or zenfolio.username / zenfolio.password in config.json, or pass --username / --password) "
            "before running this test."
        )
        return 2

    try:
        token = client.authenticate()
        print(f"[OK] Authenticated via AuthenticatePlain (token length={len(token)})")

        target = client.resolve_target_gallery(force_refresh=True)
        resolved_public_url = ZenfolioClient.derive_public_gallery_url(
            configured_url=gallery_url,
            resolved_page_url=target.page_url,
            configured_public_url=str(zf_cfg.get("public_gallery_url", "") or ""),
        )
        print("[OK] Target gallery resolved via LoadPhotoSet(level='Full', includePhotos=False):")
        print(f"     Gallery ID   : {target.gallery_id}")
        print(f"     Title        : {target.title}")
        print(f"     Type         : {target.gallery_type}")
        print(f"     Page URL     : {target.page_url}")
        print(f"     Public QR URL: {resolved_public_url}")
        print(f"     Photo Count  : {target.photo_count}")
        print(f"     Upload URL   : {_mask_upload_url(target.upload_url)} (present)")

        # Verify custom/vanity URLs (e.g. https://www.tannereli.com/plaid26) independently
        if gallery_url and ZenfolioClient.extract_gallery_id_from_url(gallery_url) is None:
            try:
                vanity_id = client._resolve_vanity_gallery_id(gallery_url, username)
                if vanity_id == target.gallery_id:
                    print(f"[OK] Vanity URL verified: {gallery_url} -> Gallery ID {vanity_id}")
                else:
                    print(
                        f"[WARN] Vanity URL {gallery_url} resolved to Gallery ID {vanity_id} "
                        f"(differs from target Gallery ID {target.gallery_id})"
                    )
            except ZenfolioError as exc:
                norm_cfg = ZenfolioClient._normalize_url_for_compare(gallery_url)
                norm_page = ZenfolioClient._normalize_url_for_compare(target.page_url)
                if norm_cfg and (norm_page == norm_cfg or norm_page.endswith(norm_cfg)):
                    print(
                        f"[OK] Vanity URL verified via PageUrl: {gallery_url} -> Gallery ID {target.gallery_id}"
                    )
                else:
                    print(
                        f"[WARN] Could not independently resolve vanity URL {gallery_url}: {exc}"
                    )

        if args.upload_test:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            remote_name = f"PartyPrintBooth_test_{stamp}.jpg"
            with tempfile.TemporaryDirectory(prefix="ppb_zf_test_") as tmp_dir:
                tmp_jpg = Path(tmp_dir) / remote_name
                _create_test_jpeg(tmp_jpg)
                print(f"\nUploading test JPEG ({tmp_jpg.stat().st_size} bytes) as {remote_name}...")
                photo_id = client.upload_photo(tmp_jpg, filename=remote_name)
                print(f"[OK] Upload succeeded! Returned Zenfolio Photo ID: {photo_id}")
                if args.cleanup:
                    client.delete_photo(photo_id)
                    print(f"[OK] Cleaned up test photo via DeletePhoto({photo_id})")

        print("\nAll Zenfolio checks PASSED.")
        return 0

    except ZenfolioAuthError as exc:
        print(f"\n[AUTH ERROR] {exc}", file=sys.stderr)
        return 1
    except ZenfolioError as exc:
        print(f"\n[ZENFOLIO ERROR] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"\n[ERROR] {exc}", file=sys.stderr)
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
