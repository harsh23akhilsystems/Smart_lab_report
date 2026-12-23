"""Application settings, loaded from environment / .env.local. Never log these values."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

AIProvider = Literal["anthropic"]

APP_DIR = Path(__file__).resolve().parents[1]  # src/app: templates, static, data, i18n
PROJECT_ROOT = APP_DIR.parents[1]  # the repository: .env files, assets/, content/, generated_pdfs/
# The folder that holds the `app` package (src/), so `BASE_DIR / "app" / ...` points into the package.
# Kept for src/app/services/pdf/export.py, a locked design file; new code uses APP_DIR or PROJECT_ROOT.
BASE_DIR = APP_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", PROJECT_ROOT / ".env.local"),
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    app_env: str = "development"
    app_base_url: str = "http://localhost:8000"
    secret_key: SecretStr = SecretStr("dev-only-change-me")

    # AI provider — server-side only. The app uses Anthropic Claude only
    # (src/app/services/ai/providers/registry.py). Any other AI_PROVIDER value stops the app at start-up.
    ai_provider: AIProvider = "anthropic"
    ai_timeout_seconds: float = 30.0  # value reading (short output)

    # Anthropic Claude (AI_PROVIDER=anthropic). Opus 5.5 always thinks and takes no temperature;
    # `effort` sets how much (low/medium/high). Determinism comes from the per-report cache.
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-opus-5-5"
    anthropic_effort: str = "low"  # consultation advice: short texts; medium took about twice as long
    anthropic_extract_effort: str = "low"  # reading values is a copy task
    anthropic_max_tokens: int = 16000
    anthropic_timeout_seconds: float = 60.0
    anthropic_consultation_timeout_seconds: float = 180.0

    # Independent evaluation of every AI advice before the patient sees it (src/app/services/ai/evaluation).
    # Off only in tests; when on, a missing or failed judge blocks the AI advice (fail closed).
    ai_eval_enabled: bool = True
    ai_judge_model: str = "claude-sonnet-5-5"
    ai_judge_timeout_seconds: float = 90.0
    # Input tokens one judge call should stay under (logged as over_budget; safety detail is never cut).
    ai_judge_input_token_budget: int = 3500
    # At most one targeted rewrite of the failing sections (0 = hold at once). Never for critical findings.
    ai_eval_max_regenerations: int = 1

    # MongoDB: the app's only database (src/app/core/db.py). Everything the app keeps is one collection.
    # MONGODB_URL_Storing / MONGODB_DB_Storing are accepted too.
    mongodb_url: str = Field(
        "mongodb://localhost:27017/", validation_alias=AliasChoices("MONGODB_URL", "MONGODB_URL_Storing")
    )
    mongodb_db: str = Field(
        "smart_lab_report", validation_alias=AliasChoices("MONGODB_DB", "MONGODB_DB_Storing")
    )
    latency_trace: bool = True  # write live request timings into report_trace (off in tests)
    # Who this deployment serves; written on every report_trace document and latency entry in MongoDB.
    tenant_id: str = "default"
    facility_id: str = "default"

    # Uploads are read in memory and never stored; only the values read from them are kept.
    max_upload_mb: int = 15

    # OCR: directory holding eng.traineddata (only if not in the system default location)
    tessdata_dir: str | None = None

    # Rules engine
    borderline_pct: float = 0.10

    # Rate limits (slowapi syntax)
    rate_limit_upload: str = "10/minute"
    rate_limit_generate: str = "5/minute"

    rate_limit_login: str = "5/minute"
    rate_limit_api: str = "120/minute"  # every /api/v1 request of one client together

    # Machine clients of /api/v1: "email=sha256-of-key", comma separated (make api-key EMAIL=…). The client
    # sends the key as X-API-Key and gets that user's role. Only hashes are kept here.
    api_keys: SecretStr = SecretStr("")
    # Other websites allowed to call /api/v1 from a browser (comma separated https origins). Empty = none.
    cors_origins: str = ""

    # Sign-in-free local mode (development only): auto sign-in + role switcher in the top bar.
    auth_disabled: bool = False
    # Demo shortcuts: pre-filled demo patient in the wizard + one-click sample report.
    demo_mode: bool = False
    session_max_age_seconds: int = 60 * 60 * 8
    # Dev-only AI inspector: the report page shows each AI request body and response (staff/doctor/admin).
    # It shows the model and its raw answers, so it is on only when AI_INSPECTOR=true is set, and never
    # outside development.
    ai_inspector: bool | None = None

    @property
    def is_dev(self) -> bool:
        return self.app_env == "development"

    @property
    def inspector_on(self) -> bool:
        return bool(self.ai_inspector) and self.is_dev

    @property
    def api_key_users(self) -> dict[str, str]:
        """SHA-256 of an API key → the email of the user it acts as."""
        pairs = (p.split("=", 1) for p in self.api_keys.get_secret_value().split(",") if "=" in p)
        return {digest.strip().lower(): email.strip().lower() for email, digest in pairs}

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_test(self) -> bool:
        return self.app_env == "test"

    def _provider_key_and_model(self) -> tuple[SecretStr | None, str]:
        return {"anthropic": (self.anthropic_api_key, self.anthropic_model)}[self.ai_provider]

    @property
    def ai_enabled(self) -> bool:
        """True when the selected provider has a key."""
        key, _ = self._provider_key_and_model()
        return bool(key and key.get_secret_value().strip())

    @property
    def anthropic_enabled(self) -> bool:
        return bool(self.anthropic_api_key and self.anthropic_api_key.get_secret_value().strip())

    @property
    def ai_model(self) -> str:
        return self._provider_key_and_model()[1]

    def validate_for_production(self) -> None:
        """Refuse to start in production with unsafe defaults (docs/SECURITY_PRIVACY.md)."""
        if self.is_dev or self.is_test:
            return
        problems = []
        if self.secret_key.get_secret_value() in ("", "dev-only-change-me"):
            problems.append("SECRET_KEY")
        if self.auth_disabled:
            problems.append("AUTH_DISABLED must be false outside development")
        if not self.app_base_url.startswith("https://"):
            problems.append("APP_BASE_URL must be https")
        if any(not o.startswith("https://") for o in self.cors_origin_list):
            problems.append("CORS_ORIGINS must list https:// origins only (no *)")
        if self.ai_inspector:
            problems.append("AI_INSPECTOR must be off outside development (it shows AI prompts and outputs)")
        if not self.ai_eval_enabled:
            problems.append("AI_EVAL_ENABLED must be true (AI advice is checked before the patient sees it)")
        if problems:
            raise RuntimeError(f"Unsafe production config: {', '.join(problems)}")


@lru_cache
def get_settings() -> Settings:
    return Settings()
