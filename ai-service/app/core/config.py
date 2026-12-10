from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_AI_SERVICE_DIR = Path(__file__).resolve().parents[2]
_ROOT_DIR = _AI_SERVICE_DIR.parent


class Settings(BaseSettings):
    """Central configuration for the ResearchOS FastAPI service."""

    model_config = SettingsConfigDict(
        env_file=(
            str(_AI_SERVICE_DIR / ".env"),
            str(_ROOT_DIR / ".env"),
            str(_ROOT_DIR / "backend" / ".env"),
            ".env",
        ),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    ENVIRONMENT: Literal["development", "test", "production"] = Field(
        default="development",
        description="Operating environment name",
    )
    AI_PORT: int | None = Field(default=None, description="Explicit AI service port")
    PORT: int = Field(default=8000, ge=1024, le=65535)
    HOST: str = Field(default="0.0.0.0")
    LOG_LEVEL: str = Field(default="INFO")

    # Database URLs
    DATABASE_URL: str | None = Field(default=None)
    TEST_DATABASE_URL: str | None = Field(default=None)

    # ── Authentication & Security ──────────────────────────────────────
    GOOGLE_CLIENT_ID: str | None = Field(default=None, description="Google OAuth Client ID")
    GOOGLE_CLIENT_SECRET: str | None = Field(default=None, description="Google OAuth Client Secret")
    GOOGLE_REDIRECT_URI: str = Field(
        default="http://localhost:8000/api/v1/auth/google/callback",
        description="OAuth callback URL",
    )
    SESSION_SECRET: str = Field(
        default="researchos-insecure-dev-session-secret-change-in-prod-32bytes",
        description="Key used for cryptographic signing of session cookies",
    )
    SESSION_COOKIE_NAME: str = Field(default="researchos_session")
    SESSION_MAX_AGE_SECONDS: int = Field(default=60 * 60 * 24 * 7)  # 7 days
    FRONTEND_URL: str = Field(default="http://localhost:5173")
    BACKEND_URL: str = Field(default="http://localhost:8000")
    CORS_ORIGINS: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )
    RATE_LIMIT_PER_MINUTE: int = Field(default=180, ge=10)

    # Document processing constraints
    MAX_PDF_SIZE_BYTES: int = Field(
        default=25 * 1024 * 1024,  # 25MB
        description="Maximum allowed PDF download size in bytes",
    )
    PDF_DOWNLOAD_TIMEOUT_SECONDS: int = Field(
        default=30,
        description="HTTP download timeout in seconds",
    )
    SEMANTIC_SCHOLAR_API_KEY: str | None = Field(
        default=None,
        description="Optional Semantic Scholar API key for higher rate limits",
    )

    # ── Gemini / LLM settings ──────────────────────────────────────────
    AI_PROVIDER: Literal["gemini"] = Field(
        default="gemini",
        description="LLM provider identifier (strictly Google Gemini)",
    )
    GEMINI_API_KEY: str | None = Field(
        default=None,
        description="Google Gemini API key for LLM and embedding calls",
    )
    GEMINI_MODEL: str = Field(
        default="gemini-3.5-flash-lite",
        description="Gemini generative model identifier",
    )
    GEMINI_EMBEDDING_MODEL: str = Field(
        default="gemini-embedding-001",
        description="Gemini embedding model for RAG vector search",
    )
    GEMINI_EMBEDDING_DIMENSIONS: int = Field(
        default=768,
        ge=128,
        le=3072,
        description="Target output dimensionality for Gemini embeddings",
    )
    GEMINI_TEMPERATURE: float = Field(
        default=0.2,
        ge=0.0,
        le=2.0,
        description="Default sampling temperature for Gemini generation",
    )
    GEMINI_MAX_OUTPUT_TOKENS: int = Field(
        default=8192,
        ge=1,
        le=65536,
        description="Default maximum output tokens per Gemini response",
    )
    GEMINI_TIMEOUT_SECONDS: float = Field(
        default=60.0,
        gt=0.0,
        description="Timeout in seconds for a single Gemini API call",
    )
    GEMINI_MAX_RETRIES: int = Field(
        default=3,
        ge=0,
        le=10,
        description="Maximum bounded retries on transient Gemini API errors",
    )
    GEMINI_MAX_TOKENS_PER_RUN: int = Field(
        default=250_000,
        ge=1000,
        description="Maximum total Gemini tokens permitted per research run",
    )
    GEMINI_MAX_REQUESTS_PER_RUN: int = Field(
        default=100,
        ge=1,
        description="Maximum total Gemini API requests permitted per research run",
    )

    @field_validator("AI_PROVIDER", mode="before")
    @classmethod
    def validate_ai_provider(cls, v: str) -> str:
        if isinstance(v, str):
            normalized = v.strip().lower()
            if normalized != "gemini":
                raise ValueError("AI_PROVIDER must be 'gemini'; other providers are not permitted.")
            return normalized
        return "gemini"

    @field_validator("LOG_LEVEL", mode="before")
    @classmethod
    def normalize_log_level(cls, v: str) -> str:
        if isinstance(v, str):
            return v.upper()
        return "INFO"

    @property
    def gemini_enabled(self) -> bool:
        """True when a Gemini API key is configured."""
        return bool(self.GEMINI_API_KEY)

    @property
    def effective_port(self) -> int:
        """Resolve active port, preferring AI_PORT over shared PORT."""
        if self.AI_PORT is not None:
            return self.AI_PORT
        return self.PORT

    @property
    def effective_database_url(self) -> str | None:
        """Resolve the active database URL based on the current environment."""
        if self.ENVIRONMENT == "test" and self.TEST_DATABASE_URL:
            return self.TEST_DATABASE_URL
        return self.DATABASE_URL

    @property
    def max_pdf_size_bytes(self) -> int:
        """Maximum allowed PDF download size in bytes."""
        return self.MAX_PDF_SIZE_BYTES

    @property
    def download_timeout_secs(self) -> int:
        """HTTP download timeout in seconds."""
        return self.PDF_DOWNLOAD_TIMEOUT_SECONDS


@lru_cache
def get_settings() -> Settings:
    """Return cached singleton instance of Settings."""
    return Settings()
