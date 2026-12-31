"""Runtime configuration from environment variables. No secrets have defaults outside dev/test."""

from __future__ import annotations

import base64
import os
from dataclasses import dataclass, field
from pathlib import Path

ENVIRONMENTS = {"development", "test", "ci", "staging", "production"}
_NON_PROD = {"development", "test", "ci"}
SERVICE_ROOT = Path(__file__).resolve().parents[2]


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


@dataclass(frozen=True)
class Settings:
    environment: str
    app_dsn: str
    worker_dsn: str
    owner_dsn: str | None
    data_key: bytes  # AES-256-GCM key sealing webhook secrets and idempotent responses
    hmac_pepper: bytes  # pepper for API-key / OTP / destination hashes
    dummy_provider_secret: bytes
    hosted_base_url: str
    coverage_path: Path
    evidence_dir: Path
    oidc_issuer: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: str | None = None
    console_base_url: str = "http://localhost:3000"
    hosted_token_ttl_seconds: int = 72 * 3600
    applicant_session_ttl_seconds: int = 2 * 3600
    console_idle_seconds: int = 30 * 60
    console_absolute_seconds: int = 12 * 3600
    api_rate_limit_per_minute: int = 600
    session_price_minor: int = 250  # hypothesis only (16_pricing); not an approved price
    extra: dict = field(default_factory=dict)

    @property
    def is_non_production(self) -> bool:
        return self.environment in _NON_PROD


def _key(name: str, environment: str, dev_fallback: bytes) -> bytes:
    raw = _env(name)
    if raw is None:
        if environment in _NON_PROD:
            return dev_fallback
        raise RuntimeError(f"{name} must be set outside development/test")
    key = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    if len(key) < 32:
        raise RuntimeError(f"{name} must decode to at least 32 bytes")
    return key[:32]


def _evidence_dir(environment: str) -> Path:
    raw = _env("VV_EVIDENCE_DIR")
    if raw:
        return Path(raw)
    return SERVICE_ROOT / ".evidence-local"  # production uses VV_EVIDENCE_BUCKET (evidence.make_store)


def load_settings(role: str = "app") -> Settings:
    """role "worker" needs only VV_WORKER_DSN, so the worker never holds the API's database login (and vice versa).
    role "tool" is for operator commands, which serve no pages."""
    environment = _env("VV_ENV", "development")
    if environment not in ENVIRONMENTS:
        raise RuntimeError(f"VV_ENV must be one of {sorted(ENVIRONMENTS)}")
    app_dsn = _env("VV_APP_DSN")
    worker_dsn = _env("VV_WORKER_DSN", app_dsn)
    if role == "worker":
        if environment not in _NON_PROD and not _env("VV_WORKER_DSN"):
            raise RuntimeError("VV_WORKER_DSN is required")
        app_dsn = app_dsn or worker_dsn
    if not app_dsn:
        raise RuntimeError(f"VV_{role.upper()}_DSN is required")
    if role == "app" and environment not in _NON_PROD:
        for name in ("VV_HOSTED_BASE_URL", "VV_CONSOLE_BASE_URL"):
            if not (_env(name) or "").startswith("https://"):
                raise RuntimeError(f"{name} must be an https address outside development/test")
    # Fixed, clearly-labelled development keys. Never valid outside development/test/ci.
    return Settings(
        environment=environment,
        app_dsn=app_dsn,
        worker_dsn=worker_dsn or app_dsn,
        owner_dsn=_env("VV_OWNER_DSN"),
        data_key=_key("VV_DATA_KEY", environment, b"dev-only-data-key-not-a-secret!!"),
        hmac_pepper=_key("VV_HMAC_PEPPER", environment, b"dev-only-hmac-pepper-not-secret!"),
        dummy_provider_secret=_key("VV_DUMMY_PROVIDER_SECRET", environment, b"dev-only-dummy-provider-secret!!")
        if environment in _NON_PROD else b"",  # the mock does not exist outside development/test/ci
        hosted_base_url=_env("VV_HOSTED_BASE_URL", "http://localhost:8000") or "",
        coverage_path=Path(_env("VV_COVERAGE_PATH", str(SERVICE_ROOT / "config/coverage/registry.json")) or ""),
        evidence_dir=_evidence_dir(environment),
        oidc_issuer=_env("VV_OIDC_ISSUER"),
        oidc_client_id=_env("VV_OIDC_CLIENT_ID"),
        oidc_client_secret=_env("VV_OIDC_CLIENT_SECRET"),
        console_base_url=_env("VV_CONSOLE_BASE_URL", "http://localhost:3000") or "",
    )
