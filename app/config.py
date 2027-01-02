"""
Environment-driven configuration for HEIC2ANY SaaS.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import tempfile

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

_ADSENSE_CLIENT_RE = re.compile(r"^ca-pub-\d{16}$")


def _get_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _get_int(name: str, default: int, minimum: int = 0) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return max(minimum, int(raw.strip()))
    except ValueError:
        return default


def _get_list(name: str, default: list[str]) -> list[str]:
    raw = os.getenv(name)
    if not raw or not raw.strip():
        return list(default)
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass(frozen=True)
class AdSenseConfig:
    """Google AdSense integration configuration."""

    enabled: bool = True
    client_id: str = "ca-pub-4088797023374994"
    slot_top: str = ""
    slot_mid: str = ""
    slot_result: str = ""
    slot_footer: str = ""
    test_mode: bool = False
    preview_placeholders: bool = False

    @property
    def has_valid_client(self) -> bool:
        return bool(_ADSENSE_CLIENT_RE.match(self.client_id))

    @property
    def is_live(self) -> bool:
        return self.enabled and self.has_valid_client

    @property
    def publisher_id(self) -> str:
        """Return 'pub-XXXXXXXXXXXXXXXX' extracted from client_id."""
        if not self.has_valid_client:
            return ""
        return self.client_id.replace("ca-", "", 1)

    def ads_txt_content(self) -> str:
        if self.has_valid_client:
            return f"google.com, {self.publisher_id}, DIRECT, f08c47fec0942fa0\n"
        return (
            "# Replace with your real Google AdSense publisher ID once approved:\n"
            "# google.com, pub-0000000000000000, DIRECT, f08c47fec0942fa0\n"
        )


@dataclass(frozen=True)
class Settings:
    """Central application settings loaded from environment variables."""

    app_name: str = "HEIC2ANY"
    tagline: str = "Convert HEIC to Any Format. Anytime. Anywhere."
    environment: str = "development"
    debug: bool = False
    site_url: str = "http://127.0.0.1:8000"
    contact_email: str = "support@heic2any.example"

    # Upload & conversion limits (max_batch_size=0 means unlimited images)
    max_file_size_mb: int = 25
    max_batch_size: int = 0
    max_image_pixels: int = 80_000_000  # ~80 MP decompression-bomb protection
    default_quality: int = 92
    max_workers: int = 2

    # Ephemeral temporary storage & auto-deletion
    temp_storage_dir: Path = field(
        default_factory=lambda: Path(tempfile.gettempdir()) / "heic2any_jobs"
    )
    file_retention_seconds: int = 900  # 15 minutes
    cleanup_interval_seconds: int = 60

    # Security & rate limiting
    rate_limit_requests: int = 120
    rate_limit_window_seconds: int = 60
    trust_proxy_headers: bool = False
    cors_origins: list[str] = field(default_factory=list)
    force_https_headers: bool = False

    # Future SaaS feature flags (disabled by default for free v1)
    enable_accounts: bool = False
    enable_history: bool = False

    # Google AdSense
    adsense: AdSenseConfig = field(default_factory=AdSenseConfig)

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    @property
    def retention_minutes(self) -> int:
        return max(1, round(self.file_retention_seconds / 60))


def load_settings() -> Settings:
    """Build Settings from environment variables."""
    temp_dir_raw = os.getenv("TEMP_STORAGE_DIR", "").strip()
    temp_dir = (
        Path(temp_dir_raw).expanduser().resolve()
        if temp_dir_raw
        else (Path(tempfile.gettempdir()) / "heic2any_jobs").resolve()
    )

    adsense = AdSenseConfig(
        enabled=_get_bool("ADSENSE_ENABLED", True),
        client_id=os.getenv("ADSENSE_CLIENT_ID", "ca-pub-4088797023374994").strip(),
        slot_top=os.getenv("ADSENSE_SLOT_TOP", "").strip(),
        slot_mid=os.getenv("ADSENSE_SLOT_MID", "").strip(),
        slot_result=os.getenv("ADSENSE_SLOT_RESULT", "").strip(),
        slot_footer=os.getenv("ADSENSE_SLOT_FOOTER", "").strip(),
        test_mode=_get_bool("ADSENSE_TEST_MODE", False),
        preview_placeholders=_get_bool("ADSENSE_PREVIEW_PLACEHOLDERS", False),
    )

    site_url = os.getenv("SITE_URL", "http://127.0.0.1:8000").strip().rstrip("/")
    environment = os.getenv("APP_ENV", "development").strip().lower()

    return Settings(
        app_name=os.getenv("APP_NAME", "HEIC2ANY").strip() or "HEIC2ANY",
        tagline=os.getenv(
            "APP_TAGLINE", "Convert HEIC to Any Format. Anytime. Anywhere."
        ).strip(),
        environment=environment,
        debug=_get_bool("APP_DEBUG", False),
        site_url=site_url,
        contact_email=os.getenv("CONTACT_EMAIL", "support@heic2any.example").strip(),
        max_file_size_mb=_get_int("MAX_FILE_SIZE_MB", 25, minimum=1),
        max_batch_size=_get_int("MAX_BATCH_SIZE", 0, minimum=0),
        max_image_pixels=_get_int("MAX_IMAGE_PIXELS", 80_000_000, minimum=1_000_000),
        default_quality=min(100, _get_int("DEFAULT_QUALITY", 92, minimum=10)),
        max_workers=_get_int("MAX_WORKERS", 2, minimum=1),
        temp_storage_dir=temp_dir,
        file_retention_seconds=_get_int("FILE_RETENTION_SECONDS", 900, minimum=30),
        cleanup_interval_seconds=_get_int("CLEANUP_INTERVAL_SECONDS", 60, minimum=10),
        rate_limit_requests=_get_int("RATE_LIMIT_REQUESTS", 120, minimum=1),
        rate_limit_window_seconds=_get_int("RATE_LIMIT_WINDOW_SECONDS", 60, minimum=5),
        trust_proxy_headers=_get_bool("TRUST_PROXY_HEADERS", False),
        cors_origins=_get_list("CORS_ORIGINS", []),
        force_https_headers=_get_bool("FORCE_HTTPS_HEADERS", environment == "production"),
        enable_accounts=_get_bool("ENABLE_ACCOUNTS", False),
        enable_history=_get_bool("ENABLE_HISTORY", False),
        adsense=adsense,
    )


settings = load_settings()
