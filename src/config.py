import copy
import json
import os
import re
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_CONFIG: Dict[str, Any] = {
    "event_name": "Plaid Holiday Party 12.04.2026",
    "printer": {
        "printer_name": "Canon SELPHY CP1500",
        "dry_run": False,
        "seconds_per_print": 41.0,
        "tray_capacity": 18,
        "ribbon_capacity": 54,
    },
    "compositor": {
        "output_width": 1800,
        "output_height": 1200,
        "dpi": 300,
        "jpeg_quality": 95,
        "photo_fit": "window",
        "bleed_shrink_percent": 0.0,
        "bleed_shrink_percent_portrait": None,
        "overlay_path": "assets/overlay.png",
        "overlay_portrait_path": "assets/overlay_portrait.png",
    },
    "overlay_branding": {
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
    },
    "zenfolio": {
        "enabled": True,
        "username": "your_zenfolio_username",
        "password": "your_zenfolio_password",
        "gallery_url": "https://www.tannerscholten.com/p143105713",
        "public_gallery_url": "https://www.tannerscholten.com/p143105713",
        "upload_filename_prefix": "Plaid_Holiday_Party",
        "gallery_id": 143105713,
        "upload_variant": "framed",
    },
    "paths": {
        "originals_dir": "shoot_folders/originals",
        "framed_dir": "shoot_folders/framed",
        "database_file": "data/booth.db",
    },
}

VALID_UPLOAD_VARIANTS = ("framed", "original", "both")
VALID_PHOTO_FITS = ("window", "cover")

_PLACEHOLDER_CREDENTIAL_VALUES = frozenset(
    {
        "",
        "your_zenfolio_username",
        "your_zenfolio_username_or_email",
        "your_zenfolio_password",
        "changeme",
        "none",
        "null",
    }
)


def _is_usable_credential(value: Any) -> bool:
    """Returns True if value is non-empty and not a known placeholder string."""
    if value is None:
        return False
    return str(value).strip().lower() not in _PLACEHOLDER_CREDENTIAL_VALUES


def _read_dotenv_file(path: Path) -> Dict[str, str]:
    """Silently parses KEY=VALUE pairs from a UTF-8 .env file (strips UTF-8 BOM if present).

    Supports optional leading `export `, skips blank/# comment lines, strips matching
    surrounding single or double quotes, and never prints or logs secret values.
    """
    result: Dict[str, str] = {}
    try:
        if not path.is_file():
            return result
        # utf-8-sig transparently strips UTF-8 BOM (\ufeff) written by PowerShell Set-Content/Out-File
        with open(path, "r", encoding="utf-8-sig") as f:
            for raw_line in f:
                line = raw_line.strip().lstrip("\ufeff")
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export ") or line.startswith("export\t"):
                    line = line[6:].strip()
                if "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip().lstrip("\ufeff")
                if not key:
                    continue
                val = val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                    val = val[1:-1]
                result[key] = val
    except OSError:
        return {}
    return result


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off", ""):
            return False
    return default


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    """Recursively merges override dict onto a deep copy of base."""
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


class Config:
    """Thread-safe configuration loader for Party Print Booth.

    Does not crash or create directories at import time if config.json is absent;
    falls back cleanly to config.example.json or built-in defaults.
    """

    def __init__(self, config_path: Optional[Path] = None):
        self._explicit_path = config_path is not None
        self.config_file: Path = Path(config_path) if config_path else (PROJECT_ROOT / "config.json")
        self._lock = threading.RLock()
        self.data: Dict[str, Any] = self._load()

    def _load(self) -> Dict[str, Any]:
        source: Optional[Path] = None
        if self.config_file.exists():
            source = self.config_file
        elif not self._explicit_path:
            example_path = PROJECT_ROOT / "config.example.json"
            if example_path.exists():
                source = example_path

        if source is None:
            return copy.deepcopy(DEFAULT_CONFIG)

        try:
            with open(source, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if not isinstance(loaded, dict):
                print(
                    f"[Config] Warning: {source} root must be a JSON object; using defaults.",
                    file=sys.stderr,
                )
                return copy.deepcopy(DEFAULT_CONFIG)
            return _deep_merge(DEFAULT_CONFIG, loaded)
        except (OSError, json.JSONDecodeError) as exc:
            print(
                f"[Config] Warning: failed to load {source} ({exc}); using defaults.",
                file=sys.stderr,
            )
            return copy.deepcopy(DEFAULT_CONFIG)

    def reload(self) -> None:
        with self._lock:
            self.data = self._load()

    def save(self) -> None:
        """Atomically writes config.json using temp file + fsync + os.replace."""
        with self._lock:
            self.config_file.parent.mkdir(parents=True, exist_ok=True)
            tmp_path: Optional[Path] = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    dir=str(self.config_file.parent),
                    prefix=f".{self.config_file.name}.",
                    suffix=".tmp",
                    delete=False,
                ) as tmp_file:
                    tmp_path = Path(tmp_file.name)
                    json.dump(self.data, tmp_file, indent=2)
                    tmp_file.write("\n")
                    tmp_file.flush()
                    os.fsync(tmp_file.fileno())
                os.replace(str(tmp_path), str(self.config_file))
            except Exception:
                if tmp_path is not None:
                    try:
                        tmp_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                raise

    def _resolve_path(self, raw_value: str) -> Path:
        expanded = os.path.expanduser(os.path.expandvars(str(raw_value)))
        p = Path(expanded)
        return p if p.is_absolute() else (PROJECT_ROOT / p)

    def ensure_directories(self) -> None:
        """Creates runtime directories on demand (never called at import time)."""
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.originals_dir.mkdir(parents=True, exist_ok=True)
        self.framed_dir.mkdir(parents=True, exist_ok=True)

    # Alias for backward compatibility
    _ensure_directories = ensure_directories

    # --- Top-Level ---

    @property
    def event_name(self) -> str:
        return str(self.data.get("event_name") or DEFAULT_CONFIG["event_name"])

    # --- Printer Section ---

    @property
    def printer_config(self) -> Dict[str, Any]:
        val = self.data.get("printer")
        return val if isinstance(val, dict) else {}

    @property
    def printer_name(self) -> str:
        return str(self.printer_config.get("printer_name") or DEFAULT_CONFIG["printer"]["printer_name"])

    @property
    def dry_run(self) -> bool:
        return _as_bool(
            self.printer_config.get("dry_run", DEFAULT_CONFIG["printer"]["dry_run"]),
            bool(DEFAULT_CONFIG["printer"]["dry_run"]),
        )

    @property
    def seconds_per_print(self) -> float:
        try:
            return max(
                0.0,
                float(
                    self.printer_config.get(
                        "seconds_per_print", DEFAULT_CONFIG["printer"]["seconds_per_print"]
                    )
                ),
            )
        except (TypeError, ValueError):
            return float(DEFAULT_CONFIG["printer"]["seconds_per_print"])

    @property
    def tray_capacity(self) -> int:
        try:
            return max(
                1,
                int(
                    self.printer_config.get(
                        "tray_capacity", DEFAULT_CONFIG["printer"]["tray_capacity"]
                    )
                ),
            )
        except (TypeError, ValueError):
            return int(DEFAULT_CONFIG["printer"]["tray_capacity"])

    @property
    def ribbon_capacity(self) -> int:
        try:
            return max(
                1,
                int(
                    self.printer_config.get(
                        "ribbon_capacity", DEFAULT_CONFIG["printer"]["ribbon_capacity"]
                    )
                ),
            )
        except (TypeError, ValueError):
            return int(DEFAULT_CONFIG["printer"]["ribbon_capacity"])

    # --- Compositor Section ---

    @property
    def compositor_config(self) -> Dict[str, Any]:
        val = self.data.get("compositor")
        return val if isinstance(val, dict) else {}

    @property
    def output_width(self) -> int:
        try:
            return max(
                1,
                int(
                    self.compositor_config.get(
                        "output_width", DEFAULT_CONFIG["compositor"]["output_width"]
                    )
                ),
            )
        except (TypeError, ValueError):
            return int(DEFAULT_CONFIG["compositor"]["output_width"])

    @property
    def output_height(self) -> int:
        try:
            return max(
                1,
                int(
                    self.compositor_config.get(
                        "output_height", DEFAULT_CONFIG["compositor"]["output_height"]
                    )
                ),
            )
        except (TypeError, ValueError):
            return int(DEFAULT_CONFIG["compositor"]["output_height"])

    @property
    def dpi(self) -> int:
        try:
            return max(
                72,
                int(self.compositor_config.get("dpi", DEFAULT_CONFIG["compositor"]["dpi"])),
            )
        except (TypeError, ValueError):
            return int(DEFAULT_CONFIG["compositor"]["dpi"])

    @property
    def jpeg_quality(self) -> int:
        try:
            val = int(
                self.compositor_config.get(
                    "jpeg_quality", DEFAULT_CONFIG["compositor"]["jpeg_quality"]
                )
            )
            return max(1, min(100, val))
        except (TypeError, ValueError):
            return int(DEFAULT_CONFIG["compositor"]["jpeg_quality"])

    @property
    def photo_fit(self) -> str:
        raw = str(
            self.compositor_config.get("photo_fit", DEFAULT_CONFIG["compositor"]["photo_fit"])
            or "window"
        ).strip().lower()
        return raw if raw in VALID_PHOTO_FITS else "window"

    @property
    def bleed_shrink_percent(self) -> float:
        try:
            val = float(
                self.compositor_config.get(
                    "bleed_shrink_percent",
                    DEFAULT_CONFIG["compositor"]["bleed_shrink_percent"],
                )
            )
            return max(0.0, min(3.0, val))
        except (TypeError, ValueError):
            return float(DEFAULT_CONFIG["compositor"]["bleed_shrink_percent"])

    @property
    def bleed_shrink_percent_portrait(self) -> float:
        raw = self.compositor_config.get("bleed_shrink_percent_portrait")
        if raw is None or raw == "":
            return self.bleed_shrink_percent
        try:
            return max(0.0, min(3.0, float(raw)))
        except (TypeError, ValueError):
            return self.bleed_shrink_percent

    @property
    def overlay_branding(self) -> Dict[str, Any]:
        defaults = copy.deepcopy(DEFAULT_CONFIG["overlay_branding"])
        raw = self.data.get("overlay_branding")
        if isinstance(raw, dict):
            defaults.update(raw)
        return defaults

    @property
    def overlay_path(self) -> Path:
        raw = self.compositor_config.get("overlay_path") or DEFAULT_CONFIG["compositor"]["overlay_path"]
        return self._resolve_path(raw)

    @property
    def overlay_portrait_path(self) -> Path:
        raw = (
            self.compositor_config.get("overlay_portrait_path")
            or DEFAULT_CONFIG["compositor"]["overlay_portrait_path"]
        )
        return self._resolve_path(raw)

    # --- Zenfolio Section ---

    @property
    def zenfolio_config(self) -> Dict[str, Any]:
        val = self.data.get("zenfolio")
        return val if isinstance(val, dict) else {}

    def _resolve_zenfolio_credential(self, env_key: str, config_key: str) -> str:
        """Resolves a Zenfolio credential safely in priority order:
        1. Process environment variable (ZENFOLIO_USERNAME / ZENFOLIO_PASSWORD)
        2. PROJECT_ROOT / '.env' (UTF-8 / UTF-8-BOM safe)
        3. Path.home() / '.env' (UTF-8 / UTF-8-BOM safe)
        4. config.json zenfolio.{username|password}
        """
        env_val = os.environ.get(env_key)
        if _is_usable_credential(env_val):
            return str(env_val).strip()

        dotenv_candidates = [PROJECT_ROOT / ".env"]
        try:
            home_env = Path.home() / ".env"
            if home_env != dotenv_candidates[0]:
                dotenv_candidates.append(home_env)
        except Exception:
            pass

        for dotenv_path in dotenv_candidates:
            file_val = _read_dotenv_file(dotenv_path).get(env_key)
            if _is_usable_credential(file_val):
                return str(file_val).strip()

        return str(self.zenfolio_config.get(config_key) or "").strip()

    @property
    def zenfolio_username(self) -> str:
        return self._resolve_zenfolio_credential("ZENFOLIO_USERNAME", "username")

    @property
    def zenfolio_password(self) -> str:
        return self._resolve_zenfolio_credential("ZENFOLIO_PASSWORD", "password")

    @property
    def zenfolio_enabled_default(self) -> bool:
        return _as_bool(
            self.zenfolio_config.get("enabled", DEFAULT_CONFIG["zenfolio"]["enabled"]),
            bool(DEFAULT_CONFIG["zenfolio"]["enabled"]),
        )

    @property
    def zenfolio_gallery_url(self) -> str:
        return str(self.zenfolio_config.get("gallery_url") or "")

    @property
    def zenfolio_public_gallery_url(self) -> str:
        return str(self.zenfolio_config.get("public_gallery_url") or "").strip()

    @property
    def zenfolio_upload_filename_prefix(self) -> str:
        raw = str(
            self.zenfolio_config.get("upload_filename_prefix")
            or DEFAULT_CONFIG["zenfolio"]["upload_filename_prefix"]
        ).strip()
        sanitized = re.sub(r"[^A-Za-z0-9_-]+", "_", raw).strip("_-")
        return sanitized if sanitized else "Plaid_Holiday_Party"

    @property
    def zenfolio_gallery_id(self) -> Optional[int]:
        raw = self.zenfolio_config.get("gallery_id")
        if raw is None or raw == "":
            return None
        try:
            cleaned = str(raw).strip().lstrip("pP")
            return int(cleaned) if cleaned else None
        except (TypeError, ValueError):
            return None

    @property
    def zenfolio_upload_variant(self) -> str:
        raw = str(self.zenfolio_config.get("upload_variant") or "framed").strip().lower()
        return raw if raw in VALID_UPLOAD_VARIANTS else "framed"

    # --- Paths Section ---

    @property
    def paths_config(self) -> Dict[str, Any]:
        val = self.data.get("paths")
        return val if isinstance(val, dict) else {}

    @property
    def originals_dir(self) -> Path:
        raw = self.paths_config.get("originals_dir") or DEFAULT_CONFIG["paths"]["originals_dir"]
        return self._resolve_path(raw)

    @property
    def framed_dir(self) -> Path:
        raw = self.paths_config.get("framed_dir") or DEFAULT_CONFIG["paths"]["framed_dir"]
        return self._resolve_path(raw)

    @property
    def database_path(self) -> Path:
        raw = self.paths_config.get("database_file") or DEFAULT_CONFIG["paths"]["database_file"]
        return self._resolve_path(raw)


# Singleton instance (safe to import without config.json or disk mutation)
config = Config()
