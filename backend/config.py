import logging
import os
import secrets
from typing import List
from pydantic import BaseModel

_logger = logging.getLogger("ayushbridge.config")
_PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
_EPHEMERAL_DEV_SECRET = secrets.token_urlsafe(48)
_EPHEMERAL_DEV_ENC_KEY = secrets.token_urlsafe(48)


def _load_dotenv() -> None:
    """Load key=value pairs from the project root .env file without external dependencies."""
    env_path = os.path.join(_PROJECT_ROOT, ".env")
    if not os.path.isfile(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8") as fh:
            for raw_line in fh:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
                    val = val[1:-1]
                if key and not os.environ.get(key):
                    os.environ[key] = val
    except OSError:
        pass


_load_dotenv()


def resolve_db_path() -> str:
    """Resolve the active SQLite database path, honoring AYUSH_DB_PATH for isolated tests."""
    override = (os.getenv("AYUSH_DB_PATH") or "").strip()
    if override:
        return os.path.abspath(override)
    return os.path.join(_PROJECT_ROOT, "data", "ayushbridge.db")


def _resolve_secret(env_var: str, fallback: str, strict: bool, demo_mode: bool) -> str:
    val = (os.getenv(env_var) or "").strip()
    placeholder_prefixes = ("CHANGE_ME", "<", "your-")
    if val and len(val) >= 32 and not any(val.startswith(p) for p in placeholder_prefixes):
        return val
    if strict and not demo_mode:
        raise RuntimeError(
            f"{env_var} must be set to a random secret (>= 32 chars) when AYUSH_STRICT_SECRETS=true and DEMO_MODE=false."
        )
    if val:
        _logger.warning("%s is shorter than 32 characters or a placeholder; using ephemeral process key.", env_var)
    else:
        _logger.warning("%s is unset; generated ephemeral per-process key.", env_var)
    return fallback


def _resolve_mongo_uri() -> str:
    return (
        (os.getenv("MONGO_URI") or "").strip()
        or (os.getenv("MONGODB_URL") or "").strip()
        or "mongodb://127.0.0.1:27017/ayushbridge_access_ai_db"
    )


_IS_DEMO = os.getenv("DEMO_MODE", "false").strip().lower() == "true"
_IS_STRICT = os.getenv("AYUSH_STRICT_SECRETS", "false").strip().lower() == "true"


class Settings(BaseModel):
    PROJECT_NAME: str = os.getenv("PROJECT_NAME", "AYUSHBridge")
    VERSION: str = os.getenv("VERSION", "2.0.0")
    API_V1_PREFIX: str = "/api/v1"
    HOST: str = os.getenv("HOST", "127.0.0.1")
    PORT: int = int(os.getenv("PORT", "8080"))

    # Terminology URIs according to ABDM & WHO
    NAMASTE_SYSTEM_URI: str = "https://namaste.ayush.gov.in/codes"
    ICD11_TM2_SYSTEM_URI: str = "http://id.who.int/icd/release/11/mms"
    ICD11_BIO_SYSTEM_URI: str = "http://id.who.int/icd/release/11/mms"
    CONCEPT_MAP_URI: str = "https://ayushbridge.org/fhir/ConceptMap/namaste-to-icd11tm2"

    # FHIR profile URIs (NRCES / ABDM)
    NRCES_CONDITION_PROFILE: str = "https://nrces.in/ndhm/fhir/r4/StructureDefinition/Condition"
    DUAL_CODING_EXTENSION_URI: str = "https://ayushbridge.org/fhir/StructureDefinition/dual-coding-metadata"

    # Security & JWT / Session Configuration
    SECRET_KEY: str = _resolve_secret("AYUSH_SECRET_KEY", _EPHEMERAL_DEV_SECRET, _IS_STRICT, _IS_DEMO)
    ENCRYPTION_KEY: str = _resolve_secret("AYUSH_ENCRYPTION_KEY", _EPHEMERAL_DEV_ENC_KEY, _IS_STRICT, _IS_DEMO)
    JWT_ALGORITHM: str = "HS256"
    JWT_ISSUER: str = "ayushbridge"
    JWT_AUDIENCE: str = "ayushbridge-api"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "60"))
    REMEMBER_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("REMEMBER_TOKEN_EXPIRE_MINUTES", "10080"))
    SESSION_COOKIE_NAME: str = "ayush_session"
    CSRF_COOKIE_NAME: str = "ayush_csrf"
    COOKIE_SECURE: bool = os.getenv("COOKIE_SECURE", "false").strip().lower() == "true"
    LOGIN_MAX_ATTEMPTS: int = int(os.getenv("LOGIN_MAX_ATTEMPTS", "5"))
    LOGIN_RATE_WINDOW_SECONDS: int = int(os.getenv("LOGIN_RATE_WINDOW_SECONDS", "300"))
    DEMO_MODE: bool = _IS_DEMO

    # CORS Configuration - Strict by default, configurable via ALLOWED_ORIGINS env
    ALLOWED_ORIGINS: List[str] = [
        o.strip() for o in os.getenv(
            "ALLOWED_ORIGINS",
            "http://127.0.0.1:8080,http://localhost:8080,http://127.0.0.1:3000,http://localhost:3000"
        ).split(",") if o.strip()
    ]

    # SQLite & MongoDB Configuration
    DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./data/ayushbridge.db")
    MONGO_URI: str = _resolve_mongo_uri()
    MONGODB_DB_NAME: str = os.getenv("MONGODB_DB_NAME", "ayushbridge_access_ai_db")

    # AI & Local SLM Configuration (Database-trained Local SLM + Optional Web Enrichment)
    LOCAL_SLM_PROVIDER: str = os.getenv("LOCAL_SLM_PROVIDER", "db_slm")
    LOCAL_SLM_MODEL: str = os.getenv("LOCAL_SLM_MODEL", "ayushbridge-db-slm-v1")
    LOCAL_SLM_BASE_URL: str = os.getenv("LOCAL_SLM_BASE_URL", "http://127.0.0.1:11434")
    WEB_ENRICHMENT_ENABLED: bool = os.getenv("WEB_ENRICHMENT_ENABLED", "true").strip().lower() != "false"
    WEB_ENRICHMENT_TIMEOUT_SECONDS: float = float(os.getenv("WEB_ENRICHMENT_TIMEOUT_SECONDS", "2.5"))
    UPLOAD_MAX_MB: int = int(os.getenv("UPLOAD_MAX_MB", "15"))
    AI_EXTERNAL_ENABLED: bool = os.getenv("AI_EXTERNAL_ENABLED", "false").strip().lower() == "true"
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
    GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-flash-lite-latest")

    # Official WHO ICD-11 API v2 Configuration (Optional; offline FTS5 remains active)
    WHO_ICD11_CLIENT_ID: str = os.getenv("WHO_ICD11_CLIENT_ID", "")
    WHO_ICD11_CLIENT_SECRET: str = os.getenv("WHO_ICD11_CLIENT_SECRET", "")
    WHO_ICD11_TOKEN_URL: str = os.getenv("WHO_ICD11_TOKEN_URL", "https://icdaccessmanagement.who.int/connect/token")
    WHO_ICD11_API_BASE: str = os.getenv("WHO_ICD11_API_BASE", "https://id.who.int/icd")
    WHO_ICD11_RELEASE_ID: str = os.getenv("WHO_ICD11_RELEASE_ID", "2024-01")
    WHO_ICD11_TIMEOUT_SECONDS: float = float(os.getenv("WHO_ICD11_TIMEOUT_SECONDS", "5.0"))

    # Runtime Environment & Logging
    AYUSH_ENV: str = os.getenv("AYUSH_ENV", "development").strip().lower()
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO").strip().upper()


settings = Settings()


def validate_production_config() -> List[str]:
    """Check security invariants for production deployments; returns a list of warnings/errors."""
    issues: List[str] = []
    if settings.AYUSH_ENV == "production":
        if settings.DEMO_MODE:
            issues.append("DEMO_MODE must be false in production.")
        if not settings.COOKIE_SECURE:
            issues.append("COOKIE_SECURE should be true for HTTPS production deployments.")
        if not (os.getenv("AYUSH_SECRET_KEY") or "").strip():
            issues.append("AYUSH_SECRET_KEY must be explicitly configured in environment.")
        if not (os.getenv("AYUSH_ENCRYPTION_KEY") or "").strip():
            issues.append("AYUSH_ENCRYPTION_KEY must be explicitly configured in environment.")
        if "*" in settings.ALLOWED_ORIGINS:
            issues.append("Wildcard '*' in ALLOWED_ORIGINS is unsafe with credentials=True.")
    return issues
