import logging
import secrets
from functools import lru_cache
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict

_config_logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # App
    APP_NAME: str = "AI Video Director"
    ENVIRONMENT: str = "development"
    DEBUG: bool = False
    API_V1_PREFIX: str = "/api/v1"
    PUBLIC_API_URL: str = "http://127.0.0.1:8000"

    # Database - require explicit configuration (no hardcoded credentials)
    DATABASE_URL: str = ""
    DATABASE_URL_SYNC: str = ""

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # Security - no hardcoded default key
    SECRET_KEY: str = ""
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    CSRF_ENABLED: bool = True

    # CORS
    BACKEND_CORS_ORIGINS: str | list[str] = "http://localhost:3000"

    # Media & Private Backups Storage (backups are strictly outside public/media roots)
    MEDIA_STORAGE_ROOT: str = "./media"
    BACKUPS_ROOT: str = "./backups"

    # FFmpeg/FFprobe paths
    FFMPEG_PATH: Optional[str] = None
    FFPROBE_PATH: Optional[str] = None

    # Upload limits
    MAX_UPLOAD_SIZE: int = 5 * 1024 * 1024 * 1024  # 5 GB

    # Storage (for Phase 2+)
    STORAGE_PROVIDER: str = "local"
    S3_ENDPOINT: Optional[str] = None
    S3_ACCESS_KEY: Optional[str] = None
    S3_SECRET_KEY: Optional[str] = None
    S3_BUCKET: Optional[str] = None

    # AI provider
    LLM_API_URL: Optional[str] = None
    LLM_API_KEY: Optional[str] = None
    LLM_MODEL: str = ""
    LLM_TIMEOUT_SECONDS: float = 60.0
    LLM_ENABLED: bool = False
    ALLOW_MOCK_AI: bool = False
    # Speech-to-text is opt-in: enabling downloads the faster-whisper model
    # on first use (~145MB for base) into the HF cache. Never implicit.
    TRANSCRIPTION_ENABLED: bool = False
    TRANSCRIPTION_TIMEOUT_SECONDS: float = 600.0

    # Perception (YOLO object detection + OCR) is opt-in and heavy: enabling
    # it and explicitly running perception downloads the YOLO weights on
    # first use.  Optional deps live in requirements-perception.txt, never
    # in core requirements.  When disabled (or deps missing) the API
    # returns an honest 501 instead of fabricating detections.
    PERCEPTION_ENABLED: bool = False
    PERCEPTION_YOLO_MODEL: str = "yolo11n.pt"
    # paddleocr (primary, heavy) | easyocr | tesseract (light, needs the
    # tesseract binary + pytesseract)
    PERCEPTION_OCR_ENGINE: str = "paddleocr"
    PERCEPTION_SAMPLE_INTERVAL_SECONDS: float = 2.0
    PERCEPTION_CONFIDENCE_THRESHOLD: float = 0.25
    PERCEPTION_MAX_FRAMES: int = 300

    # Queue/render behaviour.
    RENDER_SYNC_FALLBACK: bool = True
    CELERY_ENABLED: bool = False
    CELERY_TASK_ALWAYS_EAGER: bool = False

    @property
    def cors_origins(self) -> list[str]:
        if isinstance(self.BACKEND_CORS_ORIGINS, list):
            return [origin.strip() for origin in self.BACKEND_CORS_ORIGINS if origin.strip()]
        return [origin.strip() for origin in self.BACKEND_CORS_ORIGINS.split(",") if origin.strip()]

    def model_post_init(self, __context: object) -> None:
        environment = self.ENVIRONMENT.strip().lower()
        if not self.SECRET_KEY:
            if environment == "development":
                self.SECRET_KEY = secrets.token_urlsafe(48)
                _config_logger.warning(
                    "SECRET_KEY is not configured; generated an ephemeral development key for this process."
                )
            else:
                raise ValueError("SECRET_KEY must be set for non-development environments")

        if not self.DATABASE_URL:
            if environment == "development":
                self.DATABASE_URL = "sqlite+aiosqlite:///./ai_video_director_dev.db"
                _config_logger.warning(
                    "DATABASE_URL is not configured; defaulting to local development SQLite database."
                )
            else:
                raise ValueError("DATABASE_URL must be set for non-development environments")

        if not self.DATABASE_URL_SYNC:
            if self.DATABASE_URL.startswith("sqlite+aiosqlite:///"):
                self.DATABASE_URL_SYNC = self.DATABASE_URL.replace("sqlite+aiosqlite:///", "sqlite:///", 1)
            elif self.DATABASE_URL.startswith("postgresql+asyncpg://"):
                self.DATABASE_URL_SYNC = self.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://", 1)
            else:
                self.DATABASE_URL_SYNC = self.DATABASE_URL

        if environment in {"production", "prod"}:
            if len(self.SECRET_KEY) < 32:
                raise ValueError("SECRET_KEY must be a random value of at least 32 characters in production")
            if self.SECRET_KEY.lower() in {
                "changeme",
                "secret",
                "supersecretkey",
                "dev-only-secret-replace-before-production",
            }:
                raise ValueError("SECRET_KEY must not use a known default placeholder in production")
            if self.DEBUG:
                raise ValueError("DEBUG must be false in production")
            if "*" in self.cors_origins:
                raise ValueError("Wildcard CORS is not allowed in production")
            if "sqlite" in self.DATABASE_URL.lower():
                raise ValueError("SQLite is not allowed in production; configure PostgreSQL DATABASE_URL")
            if "postgres:postgres@" in self.DATABASE_URL or "postgres:postgres@" in self.DATABASE_URL_SYNC:
                raise ValueError("DATABASE_URL must not use default postgres:postgres credentials in production")

    def validate_production_config(self) -> dict[str, object]:
        """Audit runtime settings against production deployment safety rules."""
        import shutil
        checks = {
            "secret_key_strong": bool(self.SECRET_KEY and len(self.SECRET_KEY) >= 32),
            "debug_disabled": not bool(self.DEBUG),
            "postgres_configured": "postgresql" in str(self.DATABASE_URL).lower(),
            "redis_configured": str(self.REDIS_URL).lower().startswith(("redis://", "rediss://")),
            "cors_restricted": "*" not in self.cors_origins and len(self.cors_origins) > 0,
            "ffmpeg_present": bool(self.FFMPEG_PATH or shutil.which("ffmpeg")),
        }
        return {
            "environment": self.ENVIRONMENT,
            "production_ready": all(checks.values()),
            "checks": checks,
            "celery_enabled": bool(self.CELERY_ENABLED),
            "storage_provider": self.STORAGE_PROVIDER,
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
