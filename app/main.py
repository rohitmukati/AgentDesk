import os
import logging
logging.basicConfig(level=logging.INFO)
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.core.body_limit import BodySizeLimitMiddleware
from app.core.config import APP_VERSION, is_production, validate_runtime_config
from app.observability import configure_tracing
from app.api.routes import router as api_router
from app.api.project_routes import router as project_router
from app.api.workspace_routes import router as workspace_router
from app.web.routes import router as web_router

from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.error_handlers import (
    http_exception_handler,
    unexpected_exception_handler,
    validation_exception_handler,
)


APP_NAME = "AgentDesk API"

# Opt-in LangSmith tracing (LANGSMITH_TRACING=true + LANGSMITH_API_KEY). Must run before the first traced
# call so the secret-scrubbing client is the one LangChain caches. Does nothing when tracing is off.
configure_tracing()
# Refuse to start with an unsafe setting in staging/production (SSRF guard off, missing secrets, ...).
validate_runtime_config()
APP_ROOT = Path(__file__).resolve().parent

app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
    description=(
        "HTTP API and web interface for the LangGraph coordinator. The main agent handles "
        "normal conversation directly and delegates research requests to its research subagent. "
        "Protected API routes use JWT bearer tokens and per-user conversation ownership."
    ),
    # The interactive API docs are a development aid: hidden in staging and production.
    docs_url=None if is_production() else "/docs",
    redoc_url=None if is_production() else "/redoc",
    openapi_url=None if is_production() else "/openapi.json",
)


app.add_exception_handler(
    StarletteHTTPException,
    http_exception_handler,
)
app.add_exception_handler(
    RequestValidationError,
    validation_exception_handler,
)
app.add_exception_handler(
    Exception,
    unexpected_exception_handler,
)


cors_origins = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS",
        "http://localhost:3000,http://127.0.0.1:3000,http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")
    if origin.strip()
]
if cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Request-ID"],
    )


class SecurityHeadersMiddleware:
    """Adds basic hardening headers to every HTTP response."""

    _HEADERS = (
        (b"x-content-type-options", b"nosniff"),
        (b"x-frame-options", b"DENY"),
        (b"referrer-policy", b"strict-origin-when-cross-origin"),
    )

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                for name, value in self._HEADERS:
                    if name not in present:
                        headers.append((name, value))
                if scope.get("scheme") == "https" and b"strict-transport-security" not in present:
                    headers.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


app.add_middleware(SecurityHeadersMiddleware)
# Attachments are sent as base64 in the JSON body: refuse oversized bodies before they are read into memory.
app.add_middleware(BodySizeLimitMiddleware)

app.mount("/static", StaticFiles(directory=str(APP_ROOT / "static")), name="static")
app.include_router(api_router)
app.include_router(workspace_router)
app.include_router(project_router)
app.include_router(web_router)


@app.get("/", tags=["service"])
def root():
    return {
        "service": APP_NAME,
        "version": APP_VERSION,
        "status": "running",
        "ui": "/ui",
        "docs": "/docs",
        "health": "/health",
        "ready": "/health/ready",
        "agent_endpoint": "POST /api/v1/agent",
        "stream_endpoint": "POST /api/v1/agent/stream",
        "conversations_endpoint": "/api/v1/conversations",
    }

