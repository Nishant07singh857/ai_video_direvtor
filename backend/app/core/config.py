import logging
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_config_logger = logging.getLogger(__name__)

# Single source of truth for the release version. FastAPI ``version=``,
# health payloads, pyproject and the frontend package should all read /
# match this value (1.0.0) instead of carrying their own copies.
APP_VERSION = "1.0.0"

_PLACEHOLDER_MARKERS = (
    "replace_with",
    "replace-with",
    "changeme",
    "change_me",
    "placeholder",
    "your_secret",
    "your-secret",
)


def _is_placeholder(value: str | None) -> bool:
    """True for .env.example-style placeholder values (any length)."""
    if not value:
        return False
    lowered = value.lower()
    return any(marker in lowered for marker in _PLACEHOLDER_MARKERS)


# backend/.env resolved from this file, not the CWD: `cd backend &&
# uvicorn`, repo-root runs and the seed script all read the same file.
# A CWD .env (e.g. repo-root compose .env) still overrides it.
_BACKEND_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(_BACKEND_ENV_FILE), ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # App
    APP_NAME: str = "AI Video Director"
    APP_VERSION: str = APP_VERSION
    ENVIRONMENT: str = "development"
    DEBUG: bool = False
    # Routers are mounted under this prefix (hardcoded in app.main);
    # model_post_init rejects any other value instead of silently
    # breaking signed URLs (the only other reader) -- see audit #5.
    API_V1_PREFIX: str = "/api/v1"

    # Database - require explicit configuration (no hardcoded credentials)
    DATABASE_URL: str = ""
    DATABASE_URL_SYNC: str = ""

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # Security - no hardcoded default key
    SECRET_KEY: str = ""
    ALGORITHM: Literal["HS256", "HS384", "HS512"] = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=30, ge=5, le=1440)
    CSRF_ENABLED: bool = True
    # Only behind a proxy that strips/overwrites X-Forwarded-For: rate
    # limiting then keys on the real client IP instead of one shared
    # proxy bucket for everyone (L-5). Never enable when directly exposed.
    TRUST_PROXY: bool = False
    # Password-reset tokens are HMAC-signed, short-lived, single-purpose;
    # delivery is via operator-configured mail/webhook -- see auth API.
    PASSWORD_RESET_TOKEN_EXPIRE_MINUTES: int = Field(default=30, ge=5, le=240)
    # Chunked-upload sessions idle longer than this are swept (M-5).
    CHUNKED_UPLOAD_TTL_HOURS: int = Field(default=24, ge=1, le=720)
    # Backups kept per project; older archives pruned on create (H-5).
    BACKUP_RETENTION_PER_PROJECT: int = Field(default=10, ge=1, le=1000)
    # Global JSON/non-upload body cap enforced by middleware (H-4).
    MAX_JSON_BODY_BYTES: int = Field(default=10 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)

    # CORS
    BACKEND_CORS_ORIGINS: str | list[str] = "http://localhost:3000"

    # Media & Private Backups Storage (backups are strictly outside public/media roots)
    MEDIA_STORAGE_ROOT: str = "./media"
    BACKUPS_ROOT: str = "./backups"

    # FFmpeg/FFprobe paths
    FFMPEG_PATH: Optional[str] = None
    FFPROBE_PATH: Optional[str] = None

    # Upload limits
    MAX_UPLOAD_SIZE: int = Field(default=5 * 1024 * 1024 * 1024, ge=1024, le=50 * 1024 * 1024 * 1024)  # 5 GB

    # Storage (for Phase 2+)
    STORAGE_PROVIDER: Literal["local", "s3"] = "local"
    S3_ENDPOINT: Optional[str] = None
    S3_ACCESS_KEY: Optional[str] = None
    S3_SECRET_KEY: Optional[str] = None
    S3_BUCKET: Optional[str] = None
    S3_REGION: str = "us-east-1"

    # AI provider
    LLM_API_URL: Optional[str] = None
    LLM_API_KEY: Optional[str] = None
    LLM_MODEL: str = ""
    LLM_TIMEOUT_SECONDS: float = Field(default=60.0, gt=0, le=600)
    LLM_ENABLED: bool = False
    # Optional Hugging Face model route for the LLM planner (e.g. the
    # fine-tuned GGUF Julmi45/AIVideoDirector-Model).  Opt-in only: set
    # HF_MODEL_ID + HF_API_TOKEN (env/secret store, never hardcode) to let
    # the auto-editor planner call the HF router; unset = deterministic
    # parser / configured LLM only.  The token is never logged or echoed.
    HF_MODEL_ID: str = ""
    HF_API_TOKEN: Optional[str] = None
    HF_API_URL: str = "https://router.huggingface.co/v1/chat/completions"
    # Speech-to-text is opt-in: enabling downloads the faster-whisper model
    # on first use into the HF cache. Never implicit.
    TRANSCRIPTION_ENABLED: bool = False
    TRANSCRIPTION_TIMEOUT_SECONDS: float = Field(default=600.0, gt=0, le=7200)
    # Model size: tiny/base Hindi is poor (live evidence 2026-12-23: tiny
    # garbled romanized, base right words in Urdu script).  "small"
    # (~244MB) is the Hindi-usable default; "medium" is better still on a
    # disk-rich machine, "base"/"tiny" only for English/quick drafts.  A
    # local model directory path is also accepted.
    TRANSCRIPTION_MODEL_SIZE: str = "small"
    # Optional forced language (e.g. "hi"); empty = Whisper auto-detect.
    TRANSCRIPTION_LANGUAGE: str = ""
    # Convert Urdu-script Hindi transcript output to Devanagari.
    TRANSCRIPTION_NORMALIZE_HINDI_SCRIPT: bool = True

    # Perception (YOLO object detection + OCR).  ON by default in "auto"
    # spirit: a run uses the lightweight ONNX YOLO route when
    # onnxruntime + a local .onnx model are present (proven live
    # 2026-12-23, 0.10-0.27s/frame CPU, no torch), else ultralytics when
    # installed, else it degrades gracefully -- per-kind skip notes, and
    # an honest 501 only when nothing requested can run.  Nothing is
    # downloaded implicitly; set PERCEPTION_ENABLED=false to force off.
    # Optional deps live in requirements-perception.txt, never in core.
    PERCEPTION_ENABLED: bool = True
    # auto = ONNX first, ultralytics fallback | onnx | ultralytics
    PERCEPTION_YOLO_BACKEND: Literal["auto", "onnx", "ultralytics"] = "auto"
    PERCEPTION_YOLO_MODEL: str = "yolo11n.pt"
    # Path to a local YOLO .onnx export (yolov8n/yolov10n/yolo11n).
    # Empty = search conventional locations (./models/, media root,
    # ~/.cache/ai-video-director/).  Never auto-downloaded.
    PERCEPTION_YOLO_ONNX_MODEL: str = ""
    # tesseract (light default: binary + pytesseract, eng+hin proven) |
    # paddleocr (heavy) | easyocr (heavy)
    PERCEPTION_OCR_ENGINE: Literal["paddleocr", "easyocr", "tesseract"] = "tesseract"
    PERCEPTION_SAMPLE_INTERVAL_SECONDS: float = Field(default=2.0, gt=0, le=3600)
    PERCEPTION_CONFIDENCE_THRESHOLD: float = Field(default=0.25, ge=0.0, le=1.0)
    PERCEPTION_MAX_FRAMES: int = Field(default=900, ge=1, le=10000)
    # Custom class label mapping for generic COCO detections, e.g.
    # PERCEPTION_LABEL_MAP="teddy bear=Monto,person=Anchor".  This is a
    # user-declared rename, NOT custom training: every "teddy bear" box
    # becomes "Monto" (original label kept in bbox.original_label).
    PERCEPTION_LABEL_MAP: str = ""

    # Built-in royalty-free synthesized music beds for the auto-editor
    # (generated tones, labelled synthesized).  Uploaded music wins.
    MUSIC_BED_ENABLED: bool = True

    # Blender (real 3D scene render) is an external binary, never bundled.
    # Unset = resolve `blender` from PATH; set to an absolute path when the
    # binary lives elsewhere.  Absent/unexecutable => honest 501, and the
    # 3D *effects* (parallax/cube/3D text) keep working without it.
    BLENDER_PATH: Optional[str] = None

    # Queue/render behaviour.
    # Safe default OFF: a deploy that forgets Celery must fail renders
    # honestly, not run FFmpeg inside the API process. Local dev opts in
    # via RENDER_SYNC_FALLBACK=true (backend/.env.example does).
    RENDER_SYNC_FALLBACK: bool = False
    CELERY_ENABLED: bool = False

    # Load-hardening caps (formerly ad-hoc os.getenv reads scattered across
    # api/media, api/rendering, core/database, batch export). Defaults are
    # the exact values those reads used; invalid values now fail config
    # validation at startup instead of silently falling back.
    MEDIA_PROXY_CONCURRENCY: int = Field(default=2, ge=1, le=64)
    MEDIA_ANALYSIS_CONCURRENCY: int = Field(default=2, ge=1, le=64)
    MEDIA_BACKGROUND_MAX_PENDING: int = Field(default=50, ge=1, le=100000)
    # Parallel keyframe grabs within one media's analysis (seek+1 frame each).
    MEDIA_KEYFRAME_CONCURRENCY: int = Field(default=4, ge=1, le=64)
    # Proxy encode preset: veryfast roughly halves proxy CPU vs fast at the
    # same CRF (slightly larger file) -- proxies are previews, not masters.
    MEDIA_PROXY_PRESET: str = "veryfast"
    # On boot, requeue media left UPLOADED/PROCESSING by a restart.
    MEDIA_RECOVERY_ON_STARTUP: bool = True
    RENDER_MAX_QUEUED_PER_USER: int = Field(default=5, ge=1, le=10000)
    RENDER_MAX_QUEUE_DEPTH: int = Field(default=100, ge=1, le=1000000)
    RENDER_SYNC_FALLBACK_CONCURRENCY: int = Field(default=2, ge=1, le=64)
    RENDER_SYNC_FALLBACK_MAX_PENDING: int = Field(default=20, ge=1, le=100000)
    SQLITE_BUSY_TIMEOUT_MS: int = Field(default=30000, ge=0, le=3600000)
    # 0 = auto: min(4, cpu_count), the previous BATCH_EXPORT_* semantics.
    BATCH_EXPORT_FFMPEG_CONCURRENCY: int = Field(default=0, ge=0, le=64)

    @field_validator(
        "STORAGE_PROVIDER", "PERCEPTION_OCR_ENGINE", "PERCEPTION_YOLO_BACKEND",
        mode="before",
    )
    @classmethod
    def _lower_literal(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("ALGORITHM", mode="before")
    @classmethod
    def _upper_algorithm(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @property
    def cors_origins(self) -> list[str]:
        if isinstance(self.BACKEND_CORS_ORIGINS, list):
            return [origin.strip() for origin in self.BACKEND_CORS_ORIGINS if origin.strip()]
        return [origin.strip() for origin in self.BACKEND_CORS_ORIGINS.split(",") if origin.strip()]

    @property
    def perception_label_map(self) -> dict[str, str]:
        """Parsed PERCEPTION_LABEL_MAP ("teddy bear=Monto,person=Anchor").

        Keys are lower-cased for case-insensitive matching; malformed
        entries are ignored rather than failing startup.
        """
        mapping: dict[str, str] = {}
        for entry in (self.PERCEPTION_LABEL_MAP or "").split(","):
            if "=" not in entry:
                continue
            src, dst = entry.split("=", 1)
            src, dst = src.strip().lower(), dst.strip()
            if src and dst:
                mapping[src] = dst
        return mapping

    def llm_config_status(self) -> dict[str, object]:
        """Graceful LLM config status for UX/docs (never echoes secrets).

        ``missing`` names exactly which env vars to set; the deterministic
        parser keeps working meanwhile, so this is guidance, not an error.
        """
        missing: list[str] = []
        if not self.LLM_ENABLED:
            missing.append("LLM_ENABLED=true")
        if not self.LLM_API_URL:
            missing.append("LLM_API_URL")
        if not self.LLM_MODEL:
            missing.append("LLM_MODEL")
        configured = not missing
        return {
            "configured": configured,
            "enabled": bool(self.LLM_ENABLED),
            "endpoint_configured": bool(self.LLM_API_URL),
            "model": self.LLM_MODEL or None,
            "api_key_present": bool(self.LLM_API_KEY),
            "missing": missing,
            "hint": (
                "LLM planner ready hai."
                if configured
                else "Poori kahani-samajh ke liye OpenAI-compatible LLM "
                "configure karo: " + ", ".join(missing) +
                " (.env me set karo, server restart karo). Tab tak "
                "deterministic Hinglish parser + perception evidence "
                "se storyline banegi."
            ),
        }

    def hf_config_status(self) -> dict[str, object]:
        """Hugging Face model route status (token presence only)."""
        configured = bool(self.HF_MODEL_ID and self.HF_API_TOKEN)
        return {
            "configured": configured,
            "model_id": self.HF_MODEL_ID or None,
            "token_present": bool(self.HF_API_TOKEN),
            "hint": (
                "HF model planner ready hai (router chat completions)."
                if configured
                else "HF model use karne ke liye HF_MODEL_ID + HF_API_TOKEN "
                "set karo (token sirf env/secret store me, code me kabhi "
                "nahi). Bina iske deterministic parser chalega."
            ),
        }

    def model_post_init(self, __context: object) -> None:
        environment = self.ENVIRONMENT.strip().lower()
        if environment not in {"development", "test", "staging", "production", "prod"}:
            raise ValueError(
                "ENVIRONMENT must be one of development|test|staging|production, "
                f"got {self.ENVIRONMENT!r}"
            )
        self.ENVIRONMENT = environment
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

        if self.API_V1_PREFIX != "/api/v1":
            raise ValueError(
                "API_V1_PREFIX must be '/api/v1': routers are mounted under "
                "that prefix, any other value would break signed URLs "
                "without moving routes"
            )
        # S3 fail-fast (H-3): most of the product addresses media by local
        # filesystem path (39 get_path call sites: stream/proxy/thumbnail/
        # render/backup). Accepting STORAGE_PROVIDER=s3 booted fine and
        # then 500'd per-request. Refuse at startup, honestly, until S3
        # is implemented end-to-end (presigned stream + temp-download for
        # FFmpeg); setting S3_BUCKET/S3_ACCESS_KEY/S3_SECRET_KEY does not
        # enable it. The S3StorageService class stays for that future work.
        if self.STORAGE_PROVIDER == "s3":
            raise ValueError(
                "STORAGE_PROVIDER=s3 is not supported yet: media streaming, "
                "proxies, rendering and backup require local filesystem "
                "paths (S3_BUCKET alone cannot serve them). Use "
                "STORAGE_PROVIDER=local (shared volume in multi-container "
                "deploys) until S3 support lands."
            )
        # Staging is internet-facing like production: same guard set
        # (placeholder/short secret, DEBUG, wildcard CORS, SQLite,
        # default DB creds, celery cross-field) -- audit #6 + M-7.
        if environment in {"production", "prod", "staging"}:
            if len(self.SECRET_KEY) < 32:
                raise ValueError("SECRET_KEY must be a random value of at least 32 characters in staging/production")
            if self.SECRET_KEY.lower() in {
                "changeme",
                "secret",
                "supersecretkey",
                "dev-only-secret-replace-before-production",
            } or _is_placeholder(self.SECRET_KEY):
                raise ValueError("SECRET_KEY must not use a known default placeholder in staging/production")
            for _name, _value in (
                ("DATABASE_URL", self.DATABASE_URL),
                ("DATABASE_URL_SYNC", self.DATABASE_URL_SYNC),
                ("REDIS_URL", self.REDIS_URL),
                ("S3_ACCESS_KEY", self.S3_ACCESS_KEY),
                ("S3_SECRET_KEY", self.S3_SECRET_KEY),
                ("LLM_API_KEY", self.LLM_API_KEY),
            ):
                if _is_placeholder(_value):
                    raise ValueError(
                        f"{_name} still contains a placeholder value; "
                        "set a real value in production"
                    )
            if self.DEBUG:
                raise ValueError("DEBUG must be false in staging/production")
            if "*" in self.cors_origins:
                raise ValueError("Wildcard CORS is not allowed in staging/production")
            if "sqlite" in self.DATABASE_URL.lower():
                raise ValueError("SQLite is not allowed in staging/production; configure PostgreSQL DATABASE_URL")
            if "postgres:postgres@" in self.DATABASE_URL or "postgres:postgres@" in self.DATABASE_URL_SYNC:
                raise ValueError("DATABASE_URL must not use default postgres:postgres credentials")
            if environment in {"production", "prod"} and self.RENDER_SYNC_FALLBACK:
                raise ValueError(
                    "RENDER_SYNC_FALLBACK must be false in production; "
                    "renders belong on Celery workers, not in the API process"
                )
            if not self.CELERY_ENABLED and self.RENDER_SYNC_FALLBACK:
                raise ValueError(
                    "CELERY_ENABLED=false with RENDER_SYNC_FALLBACK=true is "
                    "not allowed in staging/production: renders would run "
                    "inside the API process; enable Celery workers"
                )
            if environment in {"production", "prod"}:
                _redis_authority = str(self.REDIS_URL).split("://", 1)[-1]
                if "@" not in _redis_authority:
                    raise ValueError(
                        "REDIS_URL must include a password in production "
                        "(redis://:password@host:6379/0)"
                    )

    def validate_production_config(self) -> dict[str, object]:
        """Audit runtime settings against production deployment safety rules."""
        import shutil
        checks = {
            "secret_key_strong": bool(
                self.SECRET_KEY and len(self.SECRET_KEY) >= 32 and not _is_placeholder(self.SECRET_KEY)
            ),
            "debug_disabled": not bool(self.DEBUG),
            "postgres_configured": "postgresql" in str(self.DATABASE_URL).lower(),
            "redis_configured": str(self.REDIS_URL).lower().startswith(("redis://", "rediss://")),
            "redis_authenticated": "@" in str(self.REDIS_URL).split("://", 1)[-1],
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
