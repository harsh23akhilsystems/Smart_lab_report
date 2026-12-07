"""Application settings, loaded from environment / .env.local. Never log these values."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

AIProvider = Literal["openai", "groq", "anthropic"]

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(BASE_DIR / ".env", BASE_DIR / ".env.local"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    app_base_url: str = "http://localhost:8000"
    secret_key: SecretStr = SecretStr("dev-only-change-me")

    database_url: str = f"sqlite:///{BASE_DIR / 'augastam.db'}"

    # AI provider — server-side only. Keys are never rendered into templates or sent to the browser.
    # Which AI writes the advice. Any other value stops the app at start-up with a clear error
    # (it used to fall back to Groq silently). Providers: app/services/ai/providers.py.
    ai_provider: AIProvider = "openai"
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-6-luna"
    openai_base_url: str | None = None  # optional (e.g. a proxy / Azure-compatible endpoint)
    ai_temperature: float = 0.2
    ai_timeout_seconds: float = 30.0  # value extraction (short output)
    # The consultation returns ~2-3k tokens of JSON (~30-35 s); 30 s made it time out every time.
    ai_consultation_timeout_seconds: float = 90.0
    # Reading values is a copy task: no reasoning needed ("" = model default). OpenAI only.
    ai_extract_reasoning_effort: str = "none"
    # Reasoning models (e.g. gpt-5.x) accept temperature/seed ONLY with reasoning_effort "none"; with
    # reasoning on, temperature 0.2 is rejected (400) and the call would run at temperature 1, which
    # breaks the ≤ 0.2 determinism rule. "" = model default.
    ai_consultation_reasoning_effort: str = "none"

    # Groq (alternative provider: AI_PROVIDER=groq)
    groq_api_key: SecretStr | None = None
    groq_model: str = "llama-3.3-70b-versatile"
    groq_temperature: float = 0.2
    groq_timeout_seconds: float = 30.0
    groq_consultation_timeout_seconds: float = 90.0

    # Anthropic Claude (AI_PROVIDER=anthropic). Opus 5.5 always thinks and takes no temperature;
    # `effort` sets how much (low/medium/high). Determinism comes from the per-report cache.
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-opus-5-5"
    anthropic_effort: str = "medium"  # consultation advice
    anthropic_extract_effort: str = "low"  # reading values is a copy task
    anthropic_max_tokens: int = 16000
    anthropic_timeout_seconds: float = 60.0
    anthropic_consultation_timeout_seconds: float = 180.0

    # MongoDB copy for MongoDB Compass (optional): latency traces are written here when set;
    # `make mongo-sync` copies the SQL data. The app's own data always stays in DATABASE_URL.
    mongodb_url: str | None = None
    mongodb_db: str = "smart_lab_report"
    # Who this deployment serves; written on every report_trace document and latency entry in MongoDB.
    tenant_id: str = "default"
    facility_id: str = "default"

    # File storage
    storage_backend: str = "local"  # "local" | "s3"
    upload_dir: Path = BASE_DIR / "uploads"
    file_encryption_key: SecretStr | None = None  # Fernet key; required outside development
    max_upload_mb: int = 15
    s3_bucket: str | None = None
    s3_endpoint_url: str | None = None
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None
    s3_region: str | None = None

    # OCR: directory holding eng.traineddata (only if not in the system default location)
    tessdata_dir: str | None = None

    # Rules engine
    borderline_pct: float = 0.10

    # Rate limits (slowapi syntax)
    rate_limit_upload: str = "10/minute"
    rate_limit_generate: str = "5/minute"

    rate_limit_login: str = "5/minute"

    # Sign-in-free local mode (development only): auto sign-in + role switcher in the top bar.
    auth_disabled: bool = False
    # Demo shortcuts: pre-filled demo patient in the wizard + one-click sample report.
    demo_mode: bool = False
    session_max_age_seconds: int = 60 * 60 * 8

    @property
    def is_dev(self) -> bool:
        return self.app_env == "development"

    @property
    def is_test(self) -> bool:
        return self.app_env == "test"

    @property
    def groq_enabled(self) -> bool:
        return bool(self.groq_api_key and self.groq_api_key.get_secret_value().strip())

    @property
    def openai_enabled(self) -> bool:
        return bool(self.openai_api_key and self.openai_api_key.get_secret_value().strip())

    def _provider_key_and_model(self) -> tuple[SecretStr | None, str]:
        return {
            "anthropic": (self.anthropic_api_key, self.anthropic_model),
            "openai": (self.openai_api_key, self.openai_model),
            "groq": (self.groq_api_key, self.groq_model),
        }[self.ai_provider]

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
        if not self.file_encryption_key:
            problems.append("FILE_ENCRYPTION_KEY")
        if self.auth_disabled:
            problems.append("AUTH_DISABLED must be false outside development")
        if not self.app_base_url.startswith("https://"):
            problems.append("APP_BASE_URL must be https")
        if problems:
            raise RuntimeError(f"Unsafe production config: {', '.join(problems)}")


@lru_cache
def get_settings() -> Settings:
    return Settings()
