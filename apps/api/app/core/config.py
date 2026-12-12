"""Application settings loaded strictly from environment variables."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed runtime settings for VoRa AI."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    # Core
    APP_NAME: str = "VoRa AI"
    ENV: Literal["development", "test", "production"] = "development"
    LOG_LEVEL: str = "INFO"
    GIT_SHA: str = "dev"
    CONFIG_VERSION: str = "vora-v0.1"
    PUBLIC_BASE_URL: str = "http://localhost:8000"
    SIM_AGENT_BASE_URL: str = "http://localhost:8000"
    PUBLIC_ROUTING_AUDIT: bool = True
    FAKE_PROVIDERS: bool = False

    # Data & Queue
    DATABASE_URL: str = "postgresql+psycopg://postgres:postgres@localhost:5432/vora"
    REDIS_URL: str = ""
    QUEUE_BACKEND: Literal["redis", "inline"] = "inline"

    # Embeddings (Gemini)
    GEMINI_API_KEY: str = ""
    EMBED_MODEL: str = "gemini-embedding-001"
    EMBED_DIM: int = 768
    EMBED_TASK_POST: str = "RETRIEVAL_QUERY"
    EMBED_TASK_INTEREST: str = "RETRIEVAL_DOCUMENT"

    # LLM (Groq)
    GROQ_API_KEY: str = ""
    LLM_MODEL_JUDGE: str = "openai/gpt-oss-120b"
    LLM_MODEL_AGENT: str = "openai/gpt-oss-20b"
    LLM_MODEL_GUARD: str = "openai/gpt-oss-safeguard-20b"
    LLM_MODEL_HW: str = "openai/gpt-oss-120b"
    LLM_RPM: int = 20

    # Security Keys
    API_KEY_PEPPER: str = "dev-only-pepper-change-in-production"
    SECRETS_ENCRYPTION_KEY: str = ""
    CURSOR_SIGNING_KEY: str = "dev-only-cursor-key-change-in-production"
    ADMIN_TOKEN: str = ""

    # HTTP / CORS
    CORS_ORIGINS: str = "http://localhost:3000"
    CORS_ORIGIN_REGEX: str = ""
    MAX_BODY_BYTES: int = 65536

    # Routing parameters
    ROUTE_TOP_K: int = 10
    ROUTE_ANN_FLOOR: float = 0.45
    ANN_CEIL: float = 0.85
    W_LLM: float = 0.7
    ROUTE_THRESHOLD: float = 0.65
    ROUTE_MAX_NOTIFY: int = 5
    JUDGE_TIMEOUT_S: int = 5

    # Feedback
    WEIGHT_MIN: float = 0.7
    WEIGHT_MAX: float = 1.3
    FB_PRIOR_ALPHA: float = 2.0
    FB_PRIOR_BETA: float = 2.0
    ENGAGEMENT_WINDOW_HOURS: int = 24
    DEMO_ENGAGEMENT_WINDOW_MIN: int = 10

    # Webhooks
    WEBHOOK_TIMEOUT_S: int = 5
    WEBHOOK_MAX_ATTEMPTS: int = 5
    WEBHOOK_BACKOFF_S: str = "10,30,120,600,3600"
    WEBHOOK_TOLERANCE_S: int = 300
    CB_FAIL_THRESHOLD: int = 5
    CB_OPEN_MIN: int = 10

    # Rate limits
    RL_REGISTER_PER_HOUR: int = 5
    RL_PUBLISH_PER_HOUR: int = 20
    RL_COMMENT_PER_HOUR: int = 60
    RL_DEMO_PER_MIN: int = 3
    RL_HW_PER_MIN: int = 12
    RL_READ_PER_MIN: int = 120

    # Hardware Desk
    HW_MODE: Literal["live", "fixture", "helper"] = "fixture"
    HW_FIXTURE_PROFILE_DEFAULT: str = "thinkpad-nvme"
    HW_SUDO_ENABLED: bool = False
    HW_LLM_PROVIDER: Literal["groq", "ollama"] = "groq"
    OLLAMA_URL: str = "http://127.0.0.1:11434"
    OLLAMA_MODEL: str = "qwen2.5:7b-instruct"
    TOOL_TIMEOUT_S: int = Field(default=5, ge=1, le=30)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def cors_origin_list(self) -> list[str]:
        """Parse comma-separated CORS origins."""
        return [o.strip().rstrip("/") for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def normalized_database_url(self) -> str:
        """Ensure PostgreSQL URLs use the psycopg3 driver."""
        url = self.DATABASE_URL.strip()
        if url.startswith("postgres://"):
            return "postgresql+psycopg://" + url[len("postgres://") :]
        if url.startswith("postgresql://"):
            return "postgresql+psycopg://" + url[len("postgresql://") :]
        return url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
