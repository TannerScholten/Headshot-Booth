"""
Zenfolio API 1.8 Single-Gallery Client for Party Print Booth.

Protocol summary (https://api.zenfolio.com/api/1.8/zfapi.asmx):
- JSON-RPC over HTTPS using a persistent requests.Session (connection pooling).
- Required headers: X-Zenfolio-User-Agent, User-Agent, and X-Zenfolio-Token
  (omitted during AuthenticatePlain).
- Target gallery resolution fallback chain:
    1. Explicit config zenfolio.gallery_id
    2. Regex /p(\\d+) from zenfolio.gallery_url (handles /telis/e/p143105713 cleanly)
    3. Vanity-URL fallback: ResolveResult([loginName, relativePath]) ->
       LoadGroupHierarchy([loginName, "Level1"]) PageUrl match
    4. Authoritative LoadPhotoSet([photo_set_id, "Full", False]) for UploadUrl
- Binary JPEG upload: streaming HTTP POST to UploadUrl?filename=<urlencoded>
  with Content-Type: image/jpeg; parses plain-text integer Photo ID response
  (with JSON fallback) and recovers from HTTP 401/403 by re-authenticating and
  re-fetching a fresh UploadUrl via LoadPhotoSet.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union
from urllib.parse import parse_qsl, urlencode, urlparse, urlsplit, urlunsplit

import requests

from src.config import config

logger = logging.getLogger("party_booth.zenfolio_client")

_PLACEHOLDER_VALUES = {
    "",
    "your_zenfolio_username",
    "your_zenfolio_username_or_email",
    "your_zenfolio_password",
    "changeme",
    "none",
    "null",
}

_AUTH_ERROR_CODES = {
    "E_INVALIDTOKEN",
    "E_EXPIREDTOKEN",
    "E_NOTAUTHENTICATED",
    "E_INVALIDCREDENTIALS",
    "E_ACCESSDENIED",
    "E_AUTHORIZATIONFAILED",
}

_PERMANENT_ERROR_CODES = {
    "E_NOSUCHOBJECT",
    "E_INVALIDPARAM",
    "E_UNSPECIFIED",
}


class ZenfolioError(RuntimeError):
    """Base error for Zenfolio API 1.8 operations."""


class ZenfolioAuthError(ZenfolioError):
    """Authentication, authorization, or owner-access configuration failure."""


class ZenfolioPermanentError(ZenfolioError):
    """Non-retryable per-job or configuration failure (bad file, 4xx, bad ID)."""


class ZenfolioTransientError(ZenfolioError):
    """Retryable connectivity, timeout, rate-limit, or 5xx failure."""


@dataclass(frozen=True)
class GalleryTarget:
    gallery_id: int
    title: str
    gallery_type: str
    page_url: str
    upload_url: str
    photo_count: int
    fetched_at: float


class ZenfolioClient:
    """Thread-safe Zenfolio API 1.8 single-gallery JSON-RPC and upload client."""

    API_URL = "https://api.zenfolio.com/api/1.8/zfapi.asmx"
    USER_AGENT = "PartyPrintBooth/1.0"
    UPLOAD_URL_TTL_SECONDS = 1800.0  # Proactively refresh UploadUrl every 30 min
    RPC_TIMEOUT: Tuple[float, float] = (10.0, 30.0)
    UPLOAD_TIMEOUT: Tuple[float, float] = (10.0, 180.0)

    def __init__(
        self,
        username: Optional[str] = None,
        password: Optional[str] = None,
        gallery_url: Optional[str] = None,
        gallery_id: Optional[Union[int, str]] = None,
        session: Optional[requests.Session] = None,
    ) -> None:
        self._username_override = username
        self._password_override = password
        self._gallery_url_override = gallery_url
        self._gallery_id_override = gallery_id

        self._session: requests.Session = session or requests.Session()
        self._owns_session: bool = session is None
        self._lock = threading.RLock()
        self._meta_lock = threading.Lock()
        self._rpc_id: int = 0
        self.token: Optional[str] = None
        self._owner_login_name: Optional[str] = None
        self._target: Optional[GalleryTarget] = None

    def close(self) -> None:
        with self._lock:
            if self._owns_session:
                try:
                    self._session.close()
                except Exception:
                    pass

    @property
    def cached_target(self) -> Optional[GalleryTarget]:
        """Non-blocking snapshot of cached GalleryTarget (never blocks on I/O)."""
        with self._meta_lock:
            return self._target

    def _set_cached_target(self, target: Optional[GalleryTarget]) -> None:
        with self._meta_lock:
            self._target = target

    # --- Configuration helpers (never mutate config.json) ---

    def _get_credentials(self) -> Tuple[str, str]:
        zf_cfg = config.zenfolio_config
        if self._username_override is not None:
            username = str(self._username_override or "").strip()
        elif hasattr(config, "zenfolio_username"):
            username = str(config.zenfolio_username or "").strip()
        else:
            username = str(zf_cfg.get("username", "") or "").strip()

        if self._password_override is not None:
            password = str(self._password_override or "").strip()
        elif hasattr(config, "zenfolio_password"):
            password = str(config.zenfolio_password or "").strip()
        else:
            password = str(zf_cfg.get("password", "") or "").strip()

        return username, password

    def _get_gallery_settings(self) -> Tuple[Optional[int], str]:
        zf_cfg = config.zenfolio_config
        raw_id = (
            self._gallery_id_override
            if self._gallery_id_override is not None
            else zf_cfg.get("gallery_id")
        )
        parsed_id: Optional[int] = None
        if raw_id is not None and str(raw_id).strip() != "":
            cleaned = str(raw_id).strip().lstrip("pP")
            if not cleaned.isdigit():
                raise ZenfolioPermanentError(
                    f"Invalid zenfolio.gallery_id value: {raw_id!r}"
                )
            parsed_id = int(cleaned)

        url = (
            self._gallery_url_override
            if self._gallery_url_override is not None
            else str(zf_cfg.get("gallery_url", "") or "")
        ).strip()
        return parsed_id, url

    def is_configured(self) -> bool:
        """Return True when non-placeholder credentials and a gallery target exist."""
        username, password = self._get_credentials()
        if username.lower() in _PLACEHOLDER_VALUES or password.lower() in _PLACEHOLDER_VALUES:
            return False
        try:
            gallery_id, gallery_url = self._get_gallery_settings()
        except ZenfolioPermanentError:
            return False
        return bool(gallery_id or gallery_url)

    def _next_rpc_id(self) -> int:
        with self._lock:
            self._rpc_id += 1
            return self._rpc_id

    # --- Static protocol utilities ---

    @staticmethod
    def extract_gallery_id_from_url(gallery_url: str) -> Optional[int]:
        """Extract numeric PhotoSet ID from URLs like .../telis/e/p143105713."""
        if not gallery_url:
            return None
        path = urlparse(gallery_url.strip()).path
        match = re.search(r"(?:^|/)p(\d+)(?:/|$)", path)
        if match:
            return int(match.group(1))
        return None

    @staticmethod
    def _strip_event_routing_segment(url: str) -> str:
        """Normalize Zenfolio /<user>/e/<gallery> or /e/<gallery> URLs for public viewing."""
        cleaned = (url or "").strip()
        if not cleaned:
            return ""
        parts = urlsplit(cleaned)
        path = parts.path or ""
        new_path = re.sub(r"^/([^/]+)/e(/|$)", r"/\1\2", path)
        if new_path == path:
            new_path = re.sub(r"^/e(/|$)", r"/", path)
        return urlunsplit((parts.scheme, parts.netloc, new_path, parts.query, parts.fragment))

    @staticmethod
    def derive_public_gallery_url(
        configured_url: str,
        resolved_page_url: str = "",
        configured_public_url: str = "",
    ) -> str:
        """
        Derive the clean guest-facing gallery URL for QR codes & standby screens:
        1. Explicit configured_public_url (if non-empty)
        2. Resolved PageUrl from Zenfolio LoadPhotoSet (if non-empty)
        3. Configured gallery_url with Zenfolio's /e/ routing segment stripped
           (e.g. https://www.zenfolio.com/telis/e/p143105713 -> https://www.zenfolio.com/telis/p143105713)
        """
        pub = (configured_public_url or "").strip()
        if pub:
            return pub

        resolved = (resolved_page_url or "").strip()
        if resolved:
            return ZenfolioClient._strip_event_routing_segment(resolved)

        return ZenfolioClient._strip_event_routing_segment(configured_url)

    @staticmethod
    def _looks_like_html(text: str) -> bool:
        low = (text or "").lower()
        return any(tag in low for tag in ("<!doctype", "<html", "<head", "<body"))

    @staticmethod
    def sanitize_remote_filename(filename: str, suffix: str = "") -> str:
        """Produce a clean ASCII JPEG filename with optional variant suffix."""
        base_name = Path(filename or "photo.jpg").name
        stem = Path(base_name).stem or "photo"
        safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-") or "photo"
        if suffix and not safe_stem.lower().endswith(suffix.lower()):
            safe_stem = f"{safe_stem}{suffix}"
        return f"{safe_stem}.jpg"

    @staticmethod
    def build_sequential_remote_filename(
        prefix: str, upload_number: int, suffix: str = ""
    ) -> str:
        """
        Build a clean guest-facing sequential remote JPEG filename.

        Sanitizes `prefix` to `[A-Za-z0-9_-]+` (fallback `"Event_Photo"`),
        zero-pads `max(1, int(upload_number))` to 3 digits (`001`..`999`, 4+
        digits automatically for `>= 1000`), and passes the result through
        `sanitize_remote_filename`.
        """
        safe_prefix = (
            re.sub(r"[^A-Za-z0-9_-]+", "_", str(prefix or "").strip()).strip("_-")
            or "Event_Photo"
        )
        seq_str = f"{max(1, int(upload_number)):03d}"
        return ZenfolioClient.sanitize_remote_filename(
            f"{safe_prefix}_{seq_str}{suffix}.jpg"
        )

    @staticmethod
    def build_upload_url(base_upload_url: str, filename: str) -> str:
        """Safely attach or replace ?filename=<urlencoded> on UploadUrl."""
        parts = urlsplit(base_upload_url)
        query_items = [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if k.lower() != "filename"
        ]
        query_items.append(("filename", filename))
        new_query = urlencode(query_items)
        return urlunsplit((parts.scheme, parts.netloc, parts.path, new_query, parts.fragment))

    @staticmethod
    def parse_upload_photo_id(body: str) -> int:
        """
        Parse Zenfolio's binary UploadUrl HTTP 200 response body.

        Zenfolio API 1.8 returns the newly created photo ID as a plain-text
        integer string (e.g. "1234567890"). Also supports JSON fallback while
        rejecting empty or HTML error responses.
        """
        text = (body or "").strip()
        if not text:
            raise ZenfolioTransientError("Zenfolio upload returned an empty response body")

        if ZenfolioClient._looks_like_html(text):
            raise ZenfolioTransientError(
                f"Zenfolio upload returned unexpected HTML response: {text[:160]}"
            )

        # 1. Primary API 1.8 format: plain-text integer photo ID
        if re.fullmatch(r"\d+", text):
            return int(text)

        # 2. JSON fallback (bare int, numeric string, or {"Id": ...} / {"result": ...})
        try:
            parsed = json.loads(text)
            if isinstance(parsed, int) and not isinstance(parsed, bool):
                return parsed
            if isinstance(parsed, str) and re.fullmatch(r"\d+", parsed.strip()):
                return int(parsed.strip())
            if isinstance(parsed, dict):
                candidate = parsed.get("Id") or parsed.get("id") or parsed.get("result")
                if isinstance(candidate, int) and not isinstance(candidate, bool):
                    return candidate
                if isinstance(candidate, str) and re.fullmatch(r"\d+", candidate.strip()):
                    return int(candidate.strip())
        except (ValueError, TypeError):
            pass

        raise ZenfolioTransientError(
            f"Zenfolio upload returned unparseable photo ID body: {text[:160]}"
        )

    @staticmethod
    def _classify_rpc_error(method: str, error_obj: Any) -> Tuple[str, str]:
        """Extract (code, message) from Zenfolio JSON-RPC error field."""
        if isinstance(error_obj, dict):
            code = str(error_obj.get("code") or error_obj.get("Code") or "").strip()
            msg = str(
                error_obj.get("message")
                or error_obj.get("Message")
                or error_obj
            ).strip()
            return code, msg
        msg = str(error_obj).strip()
        return "", msg

    @staticmethod
    def _is_auth_rpc_error(code: str, msg: str) -> bool:
        if code.upper() in _AUTH_ERROR_CODES:
            return True
        low = msg.lower()
        return any(
            marker in low
            for marker in (
                "invalid token",
                "expired token",
                "token expired",
                "not authenticated",
                "invalid credentials",
                "invalid login",
                "invalid password",
                "session expired",
                "e_invalidtoken",
                "e_expiredtoken",
                "e_notauthenticated",
                "access denied",
            )
        )

    # --- JSON-RPC transport ---

    def _call(
        self,
        method: str,
        params: List[Any],
        retry_on_auth_fail: bool = True,
        include_token: bool = True,
    ) -> Any:
        with self._lock:
            headers: Dict[str, str] = {
                "Content-Type": "application/json; charset=utf-8",
                "User-Agent": self.USER_AGENT,
                "X-Zenfolio-User-Agent": self.USER_AGENT,
            }
            if include_token and self.token:
                headers["X-Zenfolio-Token"] = self.token

            payload = {
                "method": method,
                "params": params,
                "id": self._next_rpc_id(),
            }

            try:
                resp = self._session.post(
                    self.API_URL,
                    json=payload,
                    headers=headers,
                    timeout=self.RPC_TIMEOUT,
                    allow_redirects=False,
                )
            except (requests.Timeout, requests.ConnectionError) as exc:
                raise ZenfolioTransientError(
                    f"Zenfolio network error during {method}: {exc}"
                ) from exc
            except requests.RequestException as exc:
                raise ZenfolioTransientError(
                    f"Zenfolio HTTP transport error during {method}: {exc}"
                ) from exc

            if resp is None:
                raise ZenfolioTransientError(
                    f"Zenfolio HTTP transport returned no response for {method}"
                )

            if 300 <= resp.status_code < 400:
                location = resp.headers.get("Location", "") if hasattr(resp, "headers") else ""
                raise ZenfolioTransientError(
                    f"Zenfolio HTTP {resp.status_code} redirect on {method} "
                    f"(possible venue Wi-Fi captive portal): {location[:160]}"
                )

            if resp.status_code in (401, 403):
                snippet = (resp.text or "")[:200]
                if self._looks_like_html(snippet):
                    raise ZenfolioTransientError(
                        f"Captive portal / proxy HTML HTTP {resp.status_code} on {method}: {snippet}"
                    )
                if retry_on_auth_fail and method != "AuthenticatePlain":
                    logger.warning(
                        "Zenfolio HTTP %s on %s; re-authenticating and retrying once",
                        resp.status_code,
                        method,
                    )
                    self.token = None
                    self._owner_login_name = None
                    self._set_cached_target(None)
                    self.authenticate()
                    return self._call(
                        method,
                        params,
                        retry_on_auth_fail=False,
                        include_token=include_token,
                    )
                raise ZenfolioAuthError(
                    f"Zenfolio HTTP {resp.status_code} on {method}: {snippet}"
                )

            if resp.status_code in (407, 408, 429) or 500 <= resp.status_code < 600:
                raise ZenfolioTransientError(
                    f"Zenfolio server HTTP {resp.status_code} on {method}: {(resp.text or '')[:200]}"
                )

            if resp.status_code >= 400:
                snippet = (resp.text or "")[:200]
                if self._looks_like_html(snippet):
                    raise ZenfolioTransientError(
                        f"Unexpected proxy/captive HTML HTTP {resp.status_code} on {method}: {snippet}"
                    )
                raise ZenfolioPermanentError(
                    f"Zenfolio HTTP {resp.status_code} on {method}: {snippet}"
                )

            try:
                body = resp.json()
            except ValueError as exc:
                raise ZenfolioTransientError(
                    f"Zenfolio returned non-JSON response for {method}: {(resp.text or '')[:200]}"
                ) from exc

            if not isinstance(body, dict):
                raise ZenfolioTransientError(
                    f"Zenfolio returned unexpected JSON payload type for {method}"
                )

            if body.get("error"):
                code, msg = self._classify_rpc_error(method, body["error"])
                if method == "AuthenticatePlain":
                    raise ZenfolioAuthError(
                        f"Zenfolio authentication failed ({code or 'AUTH'}): {msg}"
                    )
                if self._is_auth_rpc_error(code, msg):
                    if retry_on_auth_fail:
                        logger.warning(
                            "Zenfolio RPC auth error (%s) on %s; re-authenticating once",
                            code or msg[:60],
                            method,
                        )
                        self.token = None
                        self._owner_login_name = None
                        self._set_cached_target(None)
                        self.authenticate()
                        return self._call(
                            method,
                            params,
                            retry_on_auth_fail=False,
                            include_token=include_token,
                        )
                    raise ZenfolioAuthError(
                        f"Zenfolio authorization error on {method} ({code}): {msg}"
                    )
                if code.upper() in _PERMANENT_ERROR_CODES or "no such" in msg.lower():
                    raise ZenfolioPermanentError(
                        f"Zenfolio API error [{method}] ({code}): {msg}"
                    )
                raise ZenfolioTransientError(
                    f"Zenfolio API error [{method}] ({code}): {msg}"
                )

            return body.get("result")

    # --- Auth & Gallery Resolution ---

    def authenticate(self) -> str:
        """Authenticate via AuthenticatePlain without sending any stale token."""
        with self._lock:
            username, password = self._get_credentials()
            if (
                username.lower() in _PLACEHOLDER_VALUES
                or password.lower() in _PLACEHOLDER_VALUES
            ):
                raise ZenfolioAuthError(
                    "Zenfolio username/password not configured in config.json"
                )

            # Clear stale token so AuthenticatePlain never sends an expired header
            self.token = None
            self._owner_login_name = None
            token = self._call(
                "AuthenticatePlain",
                [username, password],
                retry_on_auth_fail=False,
                include_token=False,
            )
            if not isinstance(token, str) or not token.strip():
                raise ZenfolioAuthError(
                    "Zenfolio AuthenticatePlain returned an empty token"
                )
            self.token = token.strip()
            return self.token

    def ensure_authenticated(self) -> str:
        with self._lock:
            if not self.token:
                return self.authenticate()
            return self.token

    @staticmethod
    def _derive_login_and_relative_paths(
        gallery_url: str, fallback_username: str
    ) -> Tuple[str, List[str]]:
        """Derive Zenfolio loginName and candidate relative URLs from a vanity URL."""
        parsed = urlparse(gallery_url.strip())
        host = (parsed.hostname or "").lower()
        path = parsed.path or "/"
        segments = [seg for seg in path.split("/") if seg]

        login_name = fallback_username
        rel_segments = list(segments)

        if host in ("zenfolio.com", "www.zenfolio.com") and segments:
            login_name = segments[0]
            rel_segments = segments[1:]
        elif host.endswith(".zenfolio.com"):
            sub = host[: -len(".zenfolio.com")]
            if sub and sub not in ("www", "api", "up"):
                login_name = sub

        candidates: List[str] = []
        if rel_segments and rel_segments[0].lower() == "e" and len(rel_segments) > 1:
            stripped = "/" + "/".join(rel_segments[1:])
            candidates.append(stripped)
            candidates.append(stripped.lstrip("/"))
        raw_rel = "/" + "/".join(rel_segments) if rel_segments else "/"
        if raw_rel not in candidates:
            candidates.append(raw_rel)
        if raw_rel.lstrip("/") and raw_rel.lstrip("/") not in candidates:
            candidates.append(raw_rel.lstrip("/"))

        return login_name, candidates

    @staticmethod
    def _normalize_url_for_compare(url: str) -> str:
        parsed = urlparse((url or "").strip())
        path = re.sub(r"^/([^/]+)/e/", r"/\1/", parsed.path or "")
        path = re.sub(r"^/e/", "/", path)
        return path.rstrip("/").lower()

    @classmethod
    def _walk_group_elements(cls, node: Any) -> Iterable[Dict[str, Any]]:
        if not isinstance(node, dict):
            return
        yield node
        for child in node.get("Elements") or []:
            yield from cls._walk_group_elements(child)

    def _resolve_owner_login_name(self, fallback_username: str) -> str:
        """
        Resolve the authenticated owner's Zenfolio LoginName (e.g. 'telis') via
        LoadPrivateProfile so custom-domain vanity URLs (like tannereli.com/plaid26)
        resolve cleanly even when authenticating with an email address.
        """
        with self._lock:
            if self._owner_login_name:
                return self._owner_login_name
            try:
                profile = self._call("LoadPrivateProfile", [])
                if isinstance(profile, dict):
                    login_name = str(profile.get("LoginName") or "").strip()
                    if login_name:
                        self._owner_login_name = login_name
                        return login_name
            except ZenfolioError as exc:
                logger.debug(
                    "LoadPrivateProfile unavailable while resolving owner loginName: %s",
                    exc,
                )
            return fallback_username

    def _extract_gallery_id_from_public_page(self, gallery_url: str) -> Optional[int]:
        """Stage-3 vanity fallback: extract p<ID> from the live gallery HTML page."""
        url = (gallery_url or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            return None
        try:
            resp = self._session.get(
                url,
                headers={"User-Agent": self.USER_AGENT},
                timeout=self.RPC_TIMEOUT,
                allow_redirects=True,
            )
        except requests.RequestException as exc:
            logger.debug("Public vanity page fetch failed for %r: %s", url, exc)
            return None

        if getattr(resp, "status_code", 0) != 200:
            return None

        final_url = str(getattr(resp, "url", "") or "")
        from_url = self.extract_gallery_id_from_url(final_url)
        if from_url is not None:
            return from_url

        html = str(getattr(resp, "text", "") or "")
        match = re.search(
            r"(?:[/\\'\"=])p(\d{7,15})(?:[/\\?'\"&,;\s]|$)",
            html,
            re.IGNORECASE,
        )
        if match:
            return int(match.group(1))
        return None

    def _resolve_vanity_gallery_id(self, gallery_url: str, username: str) -> int:
        """
        Resolve a vanity gallery URL that lacks /p(\\d+):
        1. Resolve owner LoginName via LoadPrivateProfile (supports email login + custom domain)
        2. Try ResolveResult([loginName, relativePath])
        3. Fallback to LoadGroupHierarchy([loginName, "Level1"]) PageUrl match
        4. Fallback to public HTML page inspection (_extract_gallery_id_from_public_page)
        """
        effective_login = self._resolve_owner_login_name(username)
        login_name, rel_paths = self._derive_login_and_relative_paths(
            gallery_url, effective_login
        )

        # 1. Try API 1.8 ResolveResult
        for rel_path in rel_paths:
            try:
                res = self._call("ResolveResult", [login_name, rel_path])
            except ZenfolioError as exc:
                logger.debug("ResolveResult(%r, %r) did not match: %s", login_name, rel_path, exc)
                continue
            if isinstance(res, dict):
                ps = res.get("PhotoSet") or res.get("Gallery")
                if isinstance(ps, dict) and ps.get("Id"):
                    return int(ps["Id"])
                if res.get("Id") and str(res.get("$type", "")).lower().endswith("photoset"):
                    return int(res["Id"])

        # 2. Fallback: LoadGroupHierarchy([loginName, "Level1"]) PageUrl match
        target_norm = self._normalize_url_for_compare(gallery_url)
        hierarchy_err: Optional[ZenfolioError] = None
        root_group: Any = None
        try:
            root_group = self._call("LoadGroupHierarchy", [login_name, "Level1"])
        except ZenfolioError as exc:
            hierarchy_err = exc
            logger.debug(
                "LoadGroupHierarchy(%r, 'Level1') failed while resolving %r: %s",
                login_name,
                gallery_url,
                exc,
            )

        if root_group is not None:
            for elem in self._walk_group_elements(root_group):
                page_url = str(elem.get("PageUrl") or "")
                if not page_url or not elem.get("Id"):
                    continue
                # Only consider PhotoSets / Galleries (skip Groups)
                elem_type = str(elem.get("$type") or elem.get("Type") or "").lower()
                if "group" in elem_type and "photoset" not in elem_type and "gallery" not in elem_type:
                    continue
                cand_norm = self._normalize_url_for_compare(page_url)
                if cand_norm and (cand_norm == target_norm or target_norm.endswith(cand_norm)):
                    return int(elem["Id"])

        # 3. Fallback: fetch the public vanity URL HTML to locate the p<ID> gallery slug
        html_id = self._extract_gallery_id_from_public_page(gallery_url)
        if html_id is not None:
            return html_id

        if hierarchy_err is not None:
            raise ZenfolioPermanentError(
                f"Could not resolve Zenfolio vanity URL {gallery_url!r} ({hierarchy_err}). "
                "Set zenfolio.gallery_id explicitly in config.json."
            ) from hierarchy_err

        raise ZenfolioPermanentError(
            f"Could not resolve Zenfolio gallery for URL {gallery_url!r}. "
            "Set zenfolio.gallery_id explicitly in config.json."
        )

    def resolve_target_gallery(self, force_refresh: bool = False) -> GalleryTarget:
        """
        Resolve target gallery ID and load fresh UploadUrl via LoadPhotoSet.

        Fallback chain:
          1. Configured zenfolio.gallery_id
          2. Regex /p(\\d+) on zenfolio.gallery_url
          3. Vanity-URL fallback (ResolveResult -> LoadGroupHierarchy)
          4. LoadPhotoSet([photo_set_id, "Full", False])
        """
        with self._lock:
            now = time.monotonic()
            if (
                not force_refresh
                and self._target is not None
                and (now - self._target.fetched_at) < self.UPLOAD_URL_TTL_SECONDS
            ):
                return self._target

            self.ensure_authenticated()
            username, _ = self._get_credentials()
            gallery_id, gallery_url = self._get_gallery_settings()

            photo_set_id = gallery_id
            if photo_set_id is None:
                photo_set_id = self.extract_gallery_id_from_url(gallery_url)
            if photo_set_id is None:
                if not gallery_url:
                    raise ZenfolioPermanentError(
                        "Neither zenfolio.gallery_id nor zenfolio.gallery_url is configured"
                    )
                photo_set_id = self._resolve_vanity_gallery_id(gallery_url, username)

            # Authoritative call: level="Full" + owner token required for UploadUrl;
            # includePhotos=False avoids huge payloads during a 3-hour live event.
            photoset = self._call("LoadPhotoSet", [int(photo_set_id), "Full", False])
            if not isinstance(photoset, dict) or not photoset.get("Id"):
                raise ZenfolioPermanentError(
                    f"Zenfolio LoadPhotoSet({photo_set_id}) returned invalid data"
                )

            gallery_type = str(photoset.get("Type") or "Gallery")
            if gallery_type.lower() != "gallery":
                raise ZenfolioAuthError(
                    f"Zenfolio PhotoSet {photo_set_id} has Type={gallery_type!r}; "
                    "uploads require a Gallery (not a Collection)."
                )

            upload_url = str(photoset.get("UploadUrl") or "").strip()
            if not upload_url:
                raise ZenfolioAuthError(
                    f"Zenfolio LoadPhotoSet({photo_set_id}, 'Full', False) did not return "
                    "an UploadUrl. Verify the configured Zenfolio account owns this gallery."
                )

            target = GalleryTarget(
                gallery_id=int(photoset["Id"]),
                title=str(photoset.get("Title") or f"Gallery {photo_set_id}"),
                gallery_type=gallery_type,
                page_url=str(photoset.get("PageUrl") or gallery_url or ""),
                upload_url=upload_url,
                photo_count=int(photoset.get("PhotoCount") or 0),
                fetched_at=time.monotonic(),
            )
            self._set_cached_target(target)
            return target

    # --- Binary JPEG Upload ---

    def upload_photo(
        self,
        file_path: Union[str, Path],
        filename: Optional[str] = None,
        upload_url: Optional[str] = None,
    ) -> int:
        """
        Stream a JPEG file via HTTP POST to Zenfolio UploadUrl?filename=...
        Returns the integer Zenfolio Photo ID.

        On HTTP 401/403, invalidates token + cached UploadUrl, re-authenticates,
        re-fetches a fresh UploadUrl via LoadPhotoSet, and retries once.
        """
        path = Path(file_path)
        if not path.exists() or not path.is_file():
            raise ZenfolioPermanentError(f"Photo file not found: {path}")
        file_size = path.stat().st_size
        if file_size <= 0:
            raise ZenfolioPermanentError(f"Photo file is empty (0 bytes): {path}")

        safe_filename = self.sanitize_remote_filename(filename or path.name)

        with self._lock:
            self.ensure_authenticated()
            active_upload_url = upload_url or self.resolve_target_gallery().upload_url

            for attempt in range(2):
                post_url = self.build_upload_url(active_upload_url, safe_filename)
                headers = {
                    "User-Agent": self.USER_AGENT,
                    "X-Zenfolio-User-Agent": self.USER_AGENT,
                    "X-Zenfolio-Token": self.token or "",
                    "Content-Type": "image/jpeg",
                    "Content-Length": str(file_size),
                }

                try:
                    with open(path, "rb") as fh:
                        resp = self._session.post(
                            post_url,
                            data=fh,
                            headers=headers,
                            timeout=self.UPLOAD_TIMEOUT,
                            allow_redirects=False,
                        )
                except (requests.Timeout, requests.ConnectionError) as exc:
                    raise ZenfolioTransientError(
                        f"Network error uploading {safe_filename}: {exc}"
                    ) from exc
                except requests.RequestException as exc:
                    raise ZenfolioTransientError(
                        f"HTTP transport error uploading {safe_filename}: {exc}"
                    ) from exc

                if resp is None:
                    raise ZenfolioTransientError(
                        f"Zenfolio HTTP transport returned no response uploading {safe_filename}"
                    )

                if resp.status_code in (200, 201):
                    return self.parse_upload_photo_id(resp.text)

                if 300 <= resp.status_code < 400:
                    location = resp.headers.get("Location", "") if hasattr(resp, "headers") else ""
                    raise ZenfolioTransientError(
                        f"Zenfolio upload HTTP {resp.status_code} redirect for {safe_filename} "
                        f"(possible venue Wi-Fi captive portal): {location[:160]}"
                    )

                if resp.status_code in (401, 403):
                    snippet = (resp.text or "")[:200]
                    if self._looks_like_html(snippet):
                        raise ZenfolioTransientError(
                            f"Captive portal / proxy HTML HTTP {resp.status_code} uploading "
                            f"{safe_filename}: {snippet}"
                        )
                    if attempt == 0:
                        logger.warning(
                            "Zenfolio upload got HTTP %s for %s; re-authenticating and refreshing UploadUrl",
                            resp.status_code,
                            safe_filename,
                        )
                        self.token = None
                        self._owner_login_name = None
                        self._set_cached_target(None)
                        self.authenticate()
                        fresh_target = self.resolve_target_gallery(force_refresh=True)
                        active_upload_url = fresh_target.upload_url
                        continue
                    raise ZenfolioAuthError(
                        f"Zenfolio upload rejected with HTTP {resp.status_code} after re-auth: "
                        f"{snippet}"
                    )

                if resp.status_code in (407, 408, 429) or 500 <= resp.status_code < 600:
                    raise ZenfolioTransientError(
                        f"Zenfolio upload server HTTP {resp.status_code}: {(resp.text or '')[:200]}"
                    )

                snippet = (resp.text or "")[:200]
                if self._looks_like_html(snippet):
                    raise ZenfolioTransientError(
                        f"Unexpected proxy/captive HTML HTTP {resp.status_code} uploading "
                        f"{safe_filename}: {snippet}"
                    )

                # Non-retryable client errors (400, 413, 415, etc.)
                raise ZenfolioPermanentError(
                    f"Zenfolio upload rejected HTTP {resp.status_code}: {snippet}"
                )

        raise ZenfolioTransientError(f"Upload failed unexpectedly for {safe_filename}")

    def delete_photo(self, photo_id: int) -> None:
        """Delete a Zenfolio photo by numeric Photo ID (used for diagnostic test cleanup)."""
        with self._lock:
            self.ensure_authenticated()
            self._call("DeletePhoto", [int(photo_id)])


# Global singleton client
zenfolio_client = ZenfolioClient()
zenfolio = zenfolio_client
