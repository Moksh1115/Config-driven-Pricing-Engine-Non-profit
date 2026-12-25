"""Environment-based application settings for the NGO Pricing Engine API."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _parse_csv(raw: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in raw.split(",") if item.strip())


@dataclass(frozen=True)
class AppSettings:
    """Runtime settings loaded strictly from environment variables."""

    app_env: str
    app_version: str
    database_url: str
    default_config_path: Path
    admin_api_key: str
    viewer_api_key: str
    cors_origins: tuple[str, ...]
    max_upload_bytes: int
    rate_limit_per_minute: int
    enable_docs: bool


def load_settings() -> AppSettings:
    """Build settings from environment variables with safe local defaults."""
    app_env = os.getenv("APP_ENV", "development").strip().lower()
    default_db = f"sqlite:///{(BASE_DIR / 'data' / 'pricing_engine.db').as_posix()}"
    cfg_raw = os.getenv("PRICING_CONFIG_PATH", str(BASE_DIR / "config" / "rules.json"))

    admin_key = os.getenv("ADMIN_API_KEY", "").strip()
    viewer_key = os.getenv("VIEWER_API_KEY", "").strip()
    if app_env != "production":
        admin_key = admin_key or "dev-admin-key-change-me"
        viewer_key = viewer_key or "dev-viewer-key-change-me"

    cors_raw = os.getenv(
        "CORS_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000,http://localhost:5173"
    )
    return AppSettings(
        app_env=app_env,
        app_version=os.getenv("APP_VERSION", "1.1.0"),
        database_url=os.getenv("DATABASE_URL", default_db),
        default_config_path=Path(cfg_raw),
        admin_api_key=admin_key,
        viewer_api_key=viewer_key,
        cors_origins=_parse_csv(cors_raw),
        max_upload_bytes=int(os.getenv("MAX_UPLOAD_BYTES", str(5 * 1024 * 1024))),
        rate_limit_per_minute=int(os.getenv("RATE_LIMIT_PER_MINUTE", "240")),
        enable_docs=os.getenv("ENABLE_DOCS", "true").strip().lower() in {"1", "true", "yes"},
    )
