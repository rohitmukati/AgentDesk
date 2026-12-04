import logging
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("research_agent.config")

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def env_bool(name: str, default: bool) -> bool:
    """Read a boolean env var. Unset/empty/unrecognised values fall back to `default` (never silently to True)."""
    value = (os.getenv(name) or "").strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    return default


_ENV_ALIASES = {"dev": "development", "local": "development", "prod": "production", "stage": "staging"}
KNOWN_ENVIRONMENTS = {"development", "test", "staging", "production"}
PRODUCTION_LIKE = {"staging", "production"}


def app_env() -> str:
    value = (os.getenv("APP_ENV") or "development").strip().lower()
    return _ENV_ALIASES.get(value, value)


def is_production() -> bool:
    """True for staging and production. Read at call time so it always reflects the current environment."""
    return app_env() in PRODUCTION_LIKE

# ── Google / Gemini ────────────────────────────────────────────────────────────
GOOGLE_API_KEY       = os.getenv("GOOGLE_API_KEY")
GEMINI_MODEL         = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
GEMINI_LIGHT_MODEL   = os.getenv("GEMINI_LIGHT_MODEL") or GEMINI_MODEL

# ── Groq (fallback) ────────────────────────────────────────────────────────────
GROQ_API_KEY         = os.getenv("GROQ_API_KEY")
GROQ_MODEL           = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
GROQ_LIGHT_MODEL     = os.getenv("GROQ_LIGHT_MODEL") or GROQ_MODEL

# ── Other services ─────────────────────────────────────────────────────────────
TAVILY_API_KEY            = os.getenv("TAVILY_API_KEY")
SUPABASE_URL              = os.getenv("SUPABASE_URL")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")

# ── App ────────────────────────────────────────────────────────────────────────
APP_VERSION        = "1.5.0"  # single source: FastAPI metadata and LangSmith trace metadata
PROJECT_ROOT       = Path(__file__).resolve().parents[2]
JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY")
JWT_ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "30"))
JWT_REFRESH_TOKEN_EXPIRE_DAYS = int(os.getenv("JWT_REFRESH_TOKEN_EXPIRE_DAYS", "30"))
JWT_ISSUER = os.getenv("JWT_ISSUER", "research-agent-api")
JWT_AUDIENCE = os.getenv("JWT_AUDIENCE", "research-agent-client")

# ── Bring-your-own-key (per-user API keys) ─────────────────────────────────────
# Fernet key(s) used to encrypt users' provider keys at rest (comma-separated for rotation).
API_KEY_ENCRYPTION_KEY = os.getenv("API_KEY_ENCRYPTION_KEY")
ALLOW_SERVER_KEY_FALLBACK = env_bool("ALLOW_SERVER_KEY_FALLBACK", default=not is_production())


# ── Startup validation ─────────────────────────────────────────────────────────
class ConfigError(RuntimeError):
    """The environment asks for something that is not allowed in this deployment mode."""


def validate_runtime_config() -> list[str]:
    """Refuse to start with an unsafe configuration in staging/production."""
    env = app_env()
    if env not in KNOWN_ENVIRONMENTS:
        raise ConfigError(
            f"APP_ENV={env!r} is not recognised (use one of: {', '.join(sorted(KNOWN_ENVIRONMENTS))}). "
            "A typo here would silently disable the production safeguards."
        )
    warnings: list[str] = []
    if env not in PRODUCTION_LIKE:
        if env_bool("HOST_ACCESS_ENABLED", False):
            root = (os.getenv("HOST_ACCESS_ROOT") or "").strip()
            if not root or not os.path.isabs(root) or not os.path.isdir(root):
                warnings.append("HOST_ACCESS_ENABLED=true but HOST_ACCESS_ROOT is missing or is not an absolute path to an "
                                "existing folder: the host_* tools are NOT offered.")
        return warnings

    errors: list[str] = []
    if env_bool("HOST_ACCESS_ENABLED", False):
        errors.append("HOST_ACCESS_ENABLED=true gives the agent access to the machine it runs on. It is only for local "
                      "development and is refused when APP_ENV is staging or production: remove it from this environment.")
    if env_bool("MCP_ALLOW_PRIVATE_HOSTS", False):
        errors.append("MCP_ALLOW_PRIVATE_HOSTS=true disables the SSRF guard (localhost, private IPs, plain http).")
    if len((os.getenv("JWT_SECRET_KEY") or "").strip().encode("utf-8")) < 32:
        errors.append("JWT_SECRET_KEY must be set to at least 32 bytes of random secret material.")
    if not (os.getenv("API_KEY_ENCRYPTION_KEY") or "").strip():
        errors.append("API_KEY_ENCRYPTION_KEY is not set (users' saved provider keys cannot be encrypted).")
    try:
        workers = int(os.getenv("WEB_CONCURRENCY") or "1")
    except ValueError:
        workers = 1
    if workers > 1 and not (os.getenv("REDIS_URL") or "").strip():
        errors.append(
            f"WEB_CONCURRENCY={workers} needs REDIS_URL: the daily deep-research limit and the MCP call budget "
            "are counted per process otherwise, so the effective limit would be multiplied by the worker count."
        )
    if errors:
        raise ConfigError(f"Unsafe configuration for APP_ENV={env}:\n  - " + "\n  - ".join(errors))

    if ALLOW_SERVER_KEY_FALLBACK:
        warnings.append("ALLOW_SERVER_KEY_FALLBACK=true: users without their own key spend the server's API keys.")
    if env_bool("TRUST_PROXY_HEADERS", False):
        warnings.append("TRUST_PROXY_HEADERS=true: make sure the app is only reachable through your reverse proxy.")
    if "localhost" in (os.getenv("CORS_ORIGINS") or "") or "127.0.0.1" in (os.getenv("CORS_ORIGINS") or ""):
        warnings.append("CORS_ORIGINS contains localhost; set it to your real front-end origin(s).")
    for message in warnings:
        logger.warning("config: %s", message)
    return warnings
