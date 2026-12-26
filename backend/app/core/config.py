from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from cryptography.fernet import Fernet
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BACKEND_DIR / "data"
ASSETS_DIR = BACKEND_DIR / "assets"
SYNTHETIC_DIR = BACKEND_DIR / "synthetic"
REPORTS_DIR = BACKEND_DIR / "reports"
RULES_PATH = BACKEND_DIR / "app" / "config" / "rules.yaml"


class Settings(BaseSettings):
    """Environment settings. FERNET_KEY is required in every environment; the
    development SECRET_KEY is generated once into backend/data and never
    committed."""

    app_env: str = "development"
    secret_key: str | None = None
    access_token_expire_minutes: int = 120
    database_url: str | None = None
    fernet_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("FERNET_KEY", "FILE_ENCRYPTION_KEY"),
    )
    max_upload_mb: int = 15
    storage_dir: str | None = Field(
        default=None,
        validation_alias=AliasChoices("STORAGE_DIR", "UPLOAD_DIR"),
    )
    ocr_engine: str = "tesseract"
    tesseract_cmd: str | None = None
    tessdata_prefix: str | None = None
    cors_origins: str = Field(
        default="http://localhost:5173",
        validation_alias=AliasChoices("CORS_ORIGINS", "FRONTEND_ORIGIN"),
    )
    seed_on_start: bool = False
    login_rate_limit: int = 8
    login_rate_window_seconds: int = 300

    # QR verification. Offline signature verification stays disabled until a
    # certificate/public-key path is configured; official verification has no
    # live integration and defaults to the disabled adapter.
    qr_signature_cert_path: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "QR_SIGNATURE_CERT_PATH", "AADHAAR_QR_CERT_PATH"
        ),
    )
    official_verification_provider: str = "none"
    authenticity_enabled: bool = True

    # Notifications. Console is the safe default: external delivery is skipped
    # until the live provider is selected in production and credentials exist.
    notification_provider: str = "console"
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from_email: str | None = None
    smtp_use_tls: bool = True
    smtp_use_ssl: bool = False
    smtp_timeout_seconds: int = 15
    twilio_account_sid: str | None = None
    twilio_auth_token: str | None = None
    twilio_sms_from: str | None = None
    twilio_whatsapp_from: str | None = None
    twilio_timeout_seconds: int = 15

    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    @property
    def database_path(self) -> Path:
        if self.database_url:
            return BACKEND_DIR / "data"
        return DATA_DIR

    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{(DATA_DIR / 'admissions.db').as_posix()}"

    @property
    def cors_origin_list(self) -> list[str]:
        """Comma-separated CORS_ORIGINS parsed into the exact origins to allow."""

        return [
            origin.strip().rstrip("/")
            for origin in self.cors_origins.split(",")
            if origin.strip()
        ]

    def resolved_storage_dir(self) -> Path:
        path = Path(self.storage_dir) if self.storage_dir else DATA_DIR / "uploads"
        if not path.is_absolute():
            path = (BACKEND_DIR / path).resolve()
        return path


def _persisted_secret(filename: str, factory) -> str:
    """Keep a generated dev secret on disk so tokens survive restarts without
    ever putting a real secret in the repository."""

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = DATA_DIR / filename
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    value = factory()
    path.write_text(value, encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return value


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    environment = settings.app_env.lower()
    missing = [
        env_name
        for env_name, value in (
            ("SECRET_KEY", settings.secret_key),
            ("FERNET_KEY", settings.fernet_key),
        )
        if not value
        and (env_name == "FERNET_KEY" or environment == "production")
    ]
    if missing:
        label = "production " if environment == "production" else ""
        raise RuntimeError(
            f"Missing required {label}environment variable(s): " + ", ".join(missing)
        )

    try:
        Fernet((settings.fernet_key or "").encode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - surface a clear configuration error
        raise RuntimeError("FERNET_KEY is not a valid Fernet key.") from exc

    if not settings.secret_key:
        if environment == "test":
            settings.secret_key = "test-secret-key"
        else:
            settings.secret_key = _persisted_secret(
                "dev_secret", lambda: secrets.token_urlsafe(48)
            )
    return settings


@lru_cache
def get_rules() -> dict[str, Any]:
    with RULES_PATH.open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def rules() -> dict[str, Any]:
    return get_rules()
