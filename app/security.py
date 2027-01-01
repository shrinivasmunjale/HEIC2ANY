"""
Security utilities: file signature verification, safe filenames,
path traversal protection, rate limiting, and security headers.
"""

from __future__ import annotations

from collections import deque
from io import BytesIO
from pathlib import Path
import re
import threading
import time
from typing import Final

from fastapi import Request
from PIL import Image, UnidentifiedImageError

from app.errors import RateLimitError
from converter import WEB_INPUT_EXTENSIONS, ensure_heif_support

# Allowed MIME types reported by browsers (Android Chrome / iOS Safari / desktop)
# Note: Some browsers report HEIC as 'application/octet-stream' or empty string,
# so actual file signature + Pillow header verification is always enforced.
ALLOWED_UPLOAD_MIME_TYPES: Final[frozenset[str]] = frozenset(
    {
        "image/heic",
        "image/heif",
        "image/heic-sequence",
        "image/heif-sequence",
        "image/jpeg",
        "image/jpg",
        "image/pjpeg",
        "image/png",
        "image/webp",
        "image/avif",
        "application/octet-stream",
        "",
    }
)

# Pillow format names permitted after decoding
ALLOWED_PILLOW_FORMATS: Final[frozenset[str]] = frozenset(
    {"HEIF", "JPEG", "PNG", "WEBP", "AVIF"}
)

# ISO BMFF ftyp brands corresponding to HEIC/HEIF containers
_HEIF_BRANDS: Final[frozenset[bytes]] = frozenset(
    {
        b"heic",
        b"heix",
        b"hevc",
        b"hevx",
        b"heim",
        b"heis",
        b"hevm",
        b"hevs",
        b"mif1",
        b"msf1",
        b"miaf",
    }
)

_SAFE_ID_RE = re.compile(r"^[a-f0-9]{32}$")
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._() -]+")


def is_valid_id(value: str) -> bool:
    """Validate that a job_id or file_id is a strict lowercase 32-hex UUID."""
    return bool(_SAFE_ID_RE.match(value))


def sanitize_display_filename(filename: str | None, fallback: str = "image") -> str:
    """Strip path components and unsafe header characters from a filename."""
    if not filename:
        return fallback
    # Strip any Windows or POSIX path prefixes
    base = filename.replace("\\", "/").split("/")[-1].strip()
    # Remove control characters and characters that break Content-Disposition
    cleaned = _SAFE_NAME_RE.sub("_", base).strip(" .")
    if not cleaned:
        return fallback
    return cleaned[:120]


def safe_output_stem(filename: str | None, fallback: str = "converted") -> str:
    """Return a sanitized filename stem without extension."""
    sanitized = sanitize_display_filename(filename, fallback=fallback)
    stem = Path(sanitized).stem.strip(" .")
    return stem[:80] if stem else fallback


def ensure_within_directory(base_dir: Path, target_path: Path) -> Path:
    """Prevent path traversal by asserting target_path resolves inside base_dir."""
    resolved_base = base_dir.resolve()
    resolved_target = target_path.resolve()
    try:
        resolved_target.relative_to(resolved_base)
    except ValueError as exc:
        raise ValueError("Path traversal attempt blocked.") from exc
    return resolved_target


def detect_signature_format(header: bytes) -> str | None:
    """
    Inspect magic bytes of an uploaded file and return the detected image type.
    Returns None if the content does not match an allowed raster image signature.
    """
    if len(header) < 12:
        return None
    if header.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "WEBP"
    if header[4:8] == b"ftyp":
        brand = header[8:12].lower()
        if brand in _HEIF_BRANDS:
            return "HEIF"
        if brand in (b"avif", b"avis"):
            return "AVIF"
    return None


def validate_uploaded_image(
    filename: str | None,
    content_type: str | None,
    data: bytes,
    max_file_size_bytes: int,
    max_image_pixels: int,
) -> tuple[bool, str, str]:
    """
    Validate extension, MIME type, byte size, magic bytes, and actual image header.

    Returns:
        (is_valid, detected_extension_or_empty, user_friendly_error_message)
    """
    if not data:
        return False, "", "The uploaded file is empty."

    if len(data) > max_file_size_bytes:
        limit_mb = max_file_size_bytes // (1024 * 1024)
        return False, "", f"File exceeds the {limit_mb} MB upload limit."

    ext = Path(sanitize_display_filename(filename, fallback="image")).suffix.lower()
    if ext not in WEB_INPUT_EXTENSIONS:
        return (
            False,
            "",
            f"Unsupported file extension '{ext or '(none)'}'. "
            "Upload HEIC, HEIF, JPG, JPEG, PNG, or WEBP images.",
        )

    mime = (content_type or "").split(";")[0].strip().lower()
    if mime not in ALLOWED_UPLOAD_MIME_TYPES:
        return False, "", f"Unsupported MIME type '{mime}'."

    sig_format = detect_signature_format(data[:64])
    if sig_format is None:
        return (
            False,
            "",
            "File content does not match a valid image signature (HEIC/HEIF/JPG/PNG/WEBP).",
        )

    # Guard against decompression bombs and verify actual image structure
    ensure_heif_support()
    old_max = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = max_image_pixels
    try:
        with Image.open(BytesIO(data)) as img:
            fmt = (img.format or "").upper()
            width, height = img.size
            if fmt not in ALLOWED_PILLOW_FORMATS:
                return False, "", "Uploaded image format is not permitted."
            if width <= 0 or height <= 0 or (width * height) > max_image_pixels:
                return False, "", "Image dimensions exceed the allowed safety limit."
    except Image.DecompressionBombError:
        return False, "", "Image resolution is too large to process safely."
    except (UnidentifiedImageError, OSError, ValueError):
        return False, "", "File appears corrupted or is not a valid image."
    finally:
        Image.MAX_IMAGE_PIXELS = old_max

    canonical_ext = {
        "HEIF": ".heic" if ext in (".heic", ".heics", ".hif") else ".heif",
        "JPEG": ".jpg",
        "PNG": ".png",
        "WEBP": ".webp",
        "AVIF": ".avif",
    }.get(sig_format, ext)

    return True, canonical_ext, ""


def get_client_ip(request: Request, trust_proxy_headers: bool = False) -> str:
    """Resolve client IP address, honoring X-Forwarded-For only when trusted."""
    if trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            first_ip = forwarded.split(",")[0].strip()
            if first_ip:
                return first_ip
    return request.client.host if request.client else "unknown"


class SlidingWindowRateLimiter:
    """Thread-safe in-memory per-IP sliding-window rate limiter."""

    def __init__(self, max_requests: int, window_seconds: int) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._last_prune = time.monotonic()

    def check(self, client_key: str) -> None:
        now = time.monotonic()
        cutoff = now - self.window_seconds

        with self._lock:
            # Periodically drop idle keys to prevent unbounded memory growth
            if now - self._last_prune > max(60, self.window_seconds):
                empty_keys = [
                    k for k, dq in self._hits.items() if not dq or dq[-1] < cutoff
                ]
                for k in empty_keys:
                    del self._hits[k]
                self._last_prune = now

            bucket = self._hits.setdefault(client_key, deque())
            while bucket and bucket[0] < cutoff:
                bucket.popleft()

            if len(bucket) >= self.max_requests:
                retry_after = max(1, int(self.window_seconds - (now - bucket[0])) + 1)
                raise RateLimitError(
                    "Too many requests. Please wait a moment and try again.",
                    details={"retry_after": retry_after},
                )

            bucket.append(now)
