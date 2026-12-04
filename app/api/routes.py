import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from app.api.schemas import (
    AddMemoryRequest,
    AgentRequest,
    MemoriesResponse,
    ApiKeysResponse,
    ApprovalDecisionRequest,
    ConnectorOut,
    ConnectorsResponse,
    OAuthStartResponse,
    CreateConnectorRequest,
    UpdateConnectorRequest,
    ChatFile,
    ExportRequest,
    EditConversationMessageRequest,
    CanvasReportUpdateRequest,
    FeedbackRequest,
    FeedbackResponse,
    SaveApiKeyRequest,
    AgentResponse,
    ConversationHistoryResponse,
    ConversationListItem,
    CreateConversationResponse,
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)
from app.services.agent_service import (
    execute_agent,
    missing_configuration,
    resolve_request_keys,
    stream_agent_events,
)
from app.services import user_memory
from app.services import api_key_service, connector_approval, connector_directory, connector_oauth, connector_service, export_service, file_service
from app.core.crypto import EncryptionNotConfigured
from app.services.workspace import get_workspace
from app.observability import record_feedback
from app.core.request_keys import set_request_keys
from app.services.chat_memory import (
    ConversationNotFoundError,
    get_chat_store,
)
from app.services.auth_service import (
    authenticate_user,
    create_refresh_session,
    register_user,
    revoke_refresh_session,
    rotate_refresh_session,
)
from app.core.jwt import create_access_token, decode_access_token
from app.core.rate_limit import check_rate_limit
from app.core.config import (
    ALLOW_SERVER_KEY_FALLBACK,
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES,
    JWT_REFRESH_TOKEN_EXPIRE_DAYS,
    JWT_SECRET_KEY,
    SUPABASE_SERVICE_ROLE_KEY,
    SUPABASE_URL,
)
import jwt

router = APIRouter()
bearer_scheme = HTTPBearer(auto_error=False, bearerFormat="JWT")
_export_logger = logging.getLogger("research_agent.export")
_auth_logger = logging.getLogger("research_agent.auth")
_memory_logger = logging.getLogger("research_agent.user_memory")
_REFRESH_COOKIE_NAME = "research_agent_refresh"
_REFRESH_COOKIE_PATH = "/api/v1/auth"


def _hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _set_refresh_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        key=_REFRESH_COOKIE_NAME,
        value=token,
        max_age=JWT_REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        path=_REFRESH_COOKIE_PATH,
    )


def _clear_refresh_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=_REFRESH_COOKIE_NAME,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        path=_REFRESH_COOKIE_PATH,
    )


def _export_failure_detail(fmt: str, exc: Exception) -> str:
    """Give developers an actionable message for a missing optional export dependency."""
    if fmt == "docx" and isinstance(exc, (ImportError, ModuleNotFoundError)):
        return (
            "DOCX export dependency is missing from the Python environment running this app. "
            "Run `python -m pip install -r requirements.txt` with the app's Python, then restart the server."
        )
    return "Could not create the file. Check the application terminal for the export error, then retry."


def require_authenticated_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> str:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="A valid Bearer access token is required. Please log in.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        payload = decode_access_token(credentials.credentials)
        owner_id = str(UUID(str(payload["sub"])))
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="JWT authentication is not configured correctly.",
        ) from exc
    except (jwt.PyJWTError, KeyError, ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Access token is invalid or expired. Please log in again.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    return owner_id


@router.post(
    "/api/v1/auth/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["authentication"],
)
async def register(body: RegisterRequest, request: Request) -> UserResponse:
    check_rate_limit(request, scope="auth")
    try:
        user = await run_in_threadpool(
            register_user,
            str(body.email),
            body.password,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except RuntimeError as exc:
        _auth_logger.warning("Registration service configuration failure: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Account creation is temporarily unavailable. Please try again shortly.",
        ) from exc
    except Exception as exc:
        _auth_logger.warning("Registration failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="We couldn't create your account right now. Please try again shortly.",
        ) from exc

    return UserResponse.model_validate(user)


@router.post(
    "/api/v1/auth/login",
    response_model=TokenResponse,
    tags=["authentication"],
    summary="Login and receive a short-lived access token",
)
async def login(body: LoginRequest, request: Request, response: Response) -> TokenResponse:
    check_rate_limit(request, scope="auth")
    try:
        user = await run_in_threadpool(
            authenticate_user,
            str(body.email),
            body.password,
        )
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="That email and password combination wasn't recognised. Check them and try again.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        access_token = create_access_token(user)
        refresh_token = secrets.token_urlsafe(48)
        expires_at = datetime.now(timezone.utc) + timedelta(days=JWT_REFRESH_TOKEN_EXPIRE_DAYS)
        await run_in_threadpool(
            create_refresh_session,
            str(user["id"]),
            _hash_refresh_token(refresh_token),
            expires_at,
        )
    except HTTPException:
        raise
    except RuntimeError as exc:
        _auth_logger.warning("Login session creation failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="We couldn't start a secure session right now. Please try again in a moment.",
        ) from exc
    except Exception as exc:
        _auth_logger.warning("Login persistence failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="We couldn't save your secure session. Check the auth-session database migration and try again.",
        ) from exc

    _set_refresh_cookie(response, request, refresh_token)
    response.headers["Cache-Control"] = "no-store"
    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserResponse.model_validate(user),
    )


@router.post(
    "/api/v1/auth/refresh",
    response_model=TokenResponse,
    tags=["authentication"],
    summary="Rotate the persistent refresh session and issue a fresh access token",
)
async def refresh_session(request: Request, response: Response) -> TokenResponse | JSONResponse:
    check_rate_limit(request, scope="refresh")
    old_refresh_token = request.cookies.get(_REFRESH_COOKIE_NAME)
    if not old_refresh_token:
        error_response = JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": "Your session has expired. Please sign in again."},
            headers={"Cache-Control": "no-store"},
        )
        _clear_refresh_cookie(error_response, request)
        return error_response

    new_refresh_token = secrets.token_urlsafe(48)
    expires_at = datetime.now(timezone.utc) + timedelta(days=JWT_REFRESH_TOKEN_EXPIRE_DAYS)
    try:
        user = await run_in_threadpool(
            rotate_refresh_session,
            _hash_refresh_token(old_refresh_token),
            _hash_refresh_token(new_refresh_token),
            expires_at,
        )
        if user is None:
            error_response = JSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={"detail": "Your session has expired. Please sign in again."},
                headers={"Cache-Control": "no-store"},
            )
            _clear_refresh_cookie(error_response, request)
            return error_response
        access_token = create_access_token(user)
    except RuntimeError as exc:
        _auth_logger.warning("Session refresh configuration failure: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Session service is temporarily unavailable. Please try again shortly.",
        ) from exc
    except Exception as exc:
        _auth_logger.warning("Session refresh failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="We couldn't verify your session right now. Please try again shortly.",
        ) from exc

    _set_refresh_cookie(response, request, new_refresh_token)
    response.headers["Cache-Control"] = "no-store"
    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserResponse.model_validate(user),
    )


@router.post("/api/v1/auth/logout", tags=["authentication"])
async def logout(request: Request, response: Response) -> dict:
    refresh_token = request.cookies.get(_REFRESH_COOKIE_NAME)
    if refresh_token:
        try:
            await run_in_threadpool(revoke_refresh_session, _hash_refresh_token(refresh_token))
        except Exception as exc:
            # Always clear the browser cookie; server-side revocation errors are logged safely.
            _auth_logger.warning("Refresh-session revoke failed during logout: %s", type(exc).__name__)
    _clear_refresh_cookie(response, request)
    response.headers["Cache-Control"] = "no-store"
    return {"detail": "You've been signed out."}


@router.get("/health", tags=["service"])
def health():
    return {"status": "ok", "service": "research-agent-api"}


@router.get("/health/ready", tags=["service"])
def readiness():
    missing = missing_configuration() if ALLOW_SERVER_KEY_FALLBACK else []
    if not SUPABASE_URL:
        missing.append("SUPABASE_URL")
    if not SUPABASE_SERVICE_ROLE_KEY:
        missing.append("SUPABASE_SERVICE_ROLE_KEY")
    if len((JWT_SECRET_KEY or "").encode("utf-8")) < 32:
        missing.append("JWT_SECRET_KEY (at least 32 bytes)")
    if JWT_ACCESS_TOKEN_EXPIRE_MINUTES < 1:
        missing.append("JWT_ACCESS_TOKEN_EXPIRE_MINUTES (at least 1)")
    if JWT_REFRESH_TOKEN_EXPIRE_DAYS < 1:
        missing.append("JWT_REFRESH_TOKEN_EXPIRE_DAYS (at least 1)")
    if missing:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "not_ready",
                "missing_configuration": missing,
                "message": "Set the listed values in your local .env file, then restart the API.",
            },
        )
    return {"status": "ready", "providers_configured": ["Gemini", "Tavily", "Supabase", "JWT"]}


@router.post(
    "/api/v1/agent",
    response_model=AgentResponse,
    tags=["agent"],
    summary="Send a message to the main agent",
    description=(
        "The main agent answers normal chat directly or delegates web research to its research subagent. "
        "Conversation history is persisted. Recent turns are added to context and older turns are summarized. "
        "Research responses include source URLs collected by Tavily."
    ),
)
async def run_agent(
    body: AgentRequest,
    request: Request,
    owner_id: str = Depends(require_authenticated_user),
) -> AgentResponse:
    check_rate_limit(request, user_id=owner_id)
    return await execute_agent(body, owner_id)


@router.post("/api/v1/chat", response_model=AgentResponse, include_in_schema=False)
async def chat_alias(
    body: AgentRequest,
    request: Request,
    owner_id: str = Depends(require_authenticated_user),
) -> AgentResponse:
    check_rate_limit(request, user_id=owner_id)
    return await execute_agent(body, owner_id)


async def _stream_with_keys(keys, stream):
    # Runs inside the response task, so every task/thread the stream spawns inherits this user's keys.
    set_request_keys(keys)
    try:
        async for chunk in stream:
            yield chunk
    finally:
        await stream.aclose()


@router.post(
    "/api/v1/agent/stream",
    tags=["agent"],
    summary="Stream an agent response using Server-Sent Events",
)
async def stream_agent(
    body: AgentRequest,
    request: Request,
    owner_id: str = Depends(require_authenticated_user),
):
    check_rate_limit(request, user_id=owner_id)
    # A pure format-conversion follow-up should not depend on LLM provider keys.
    keys = None if export_service.is_format_only_request(body.query) else await run_in_threadpool(resolve_request_keys, owner_id)
    store = get_chat_store()
    try:
        conversation_id = await run_in_threadpool(
            store.ensure_conversation,
            owner_id,
            str(body.conversation_id) if body.conversation_id else None,
        )
    except ConversationNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found.") from exc

    return StreamingResponse(
        _stream_with_keys(keys, stream_agent_events(body, owner_id, conversation_id)),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/api/v1/feedback",
    response_model=FeedbackResponse,
    tags=["agent"],
    summary="Rate an answer (thumbs up/down); the score is attached to its LangSmith trace",
)
async def rate_answer(
    body: FeedbackRequest,
    request: Request,
    owner_id: str = Depends(require_authenticated_user),
) -> FeedbackResponse:
    check_rate_limit(request, user_id=owner_id)
    store = get_chat_store()
    try:
        messages, _ = await run_in_threadpool(store.get_messages, owner_id, str(body.conversation_id))
    except ConversationNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found.") from exc
    # Only the owner of the conversation can rate its answers: the request must belong to this chat.
    if not any(m.get("role") == "assistant" and m.get("request_id") == str(body.request_id) for m in messages):
        raise HTTPException(status_code=404, detail="Answer not found in this conversation.")
    recorded = await run_in_threadpool(
        lambda: record_feedback(request_id=body.request_id, owner_id=owner_id, vote=body.vote, comment=body.comment)
    )
    return FeedbackResponse(recorded=recorded)


@router.post(
    "/api/v1/conversations",
    response_model=CreateConversationResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["conversations"],
)
async def create_conversation(
    owner_id: str = Depends(require_authenticated_user),
) -> CreateConversationResponse:
    result = await run_in_threadpool(get_chat_store().create_conversation, owner_id)
    return CreateConversationResponse.model_validate(result)


@router.get(
    "/api/v1/conversations",
    response_model=list[ConversationListItem],
    tags=["conversations"],
)
async def list_conversations(
    limit: int = Query(default=30, ge=1, le=100),
    owner_id: str = Depends(require_authenticated_user),
) -> list[ConversationListItem]:
    records = await run_in_threadpool(get_chat_store().list_conversations, owner_id, limit)
    return [ConversationListItem.model_validate(record) for record in records]


@router.get(
    "/api/v1/conversations/{conversation_id}",
    response_model=ConversationHistoryResponse,
    tags=["conversations"],
)
async def get_conversation_history(
    conversation_id: UUID,
    limit: int = Query(default=500, ge=1, le=500),
    owner_id: str = Depends(require_authenticated_user),
) -> ConversationHistoryResponse:
    store = get_chat_store()
    try:
        record = await run_in_threadpool(store.get_conversation, owner_id, str(conversation_id))
        messages, has_older_messages = await run_in_threadpool(
            store.get_messages,
            owner_id,
            str(conversation_id),
            limit,
        )
    except ConversationNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found.") from exc
    return ConversationHistoryResponse(
        conversation_id=conversation_id,
        title=record["title"],
        messages=messages,
        has_older_messages=has_older_messages,
        usage_summary=record.get("usage_summary"),
    )


@router.patch(
    "/api/v1/conversations/{conversation_id}/messages/{message_id}",
    tags=["conversations"],
    summary="Edit a user prompt and remove later turns from that conversation branch",
)
async def edit_conversation_message(
    conversation_id: UUID,
    message_id: int,
    body: EditConversationMessageRequest,
    request: Request,
    owner_id: str = Depends(require_authenticated_user),
):
    check_rate_limit(request, user_id=owner_id)
    from app.agents.injection_check import find_injection
    if find_injection(body.content):
        raise HTTPException(status_code=422, detail="Your edited question looks like an attempt to override the assistant's instructions.")
    try:
        updated = await run_in_threadpool(
            get_chat_store().edit_user_message,
            owner_id,
            str(conversation_id),
            message_id,
            body.content,
        )
    except ConversationNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found.") from exc
    if not updated:
        raise HTTPException(status_code=404, detail="User message not found in this conversation.")
    return {"updated": True, "conversation_id": str(conversation_id), "message_id": message_id}


@router.put(
    "/api/v1/conversations/{conversation_id}/messages/{message_id}",
    tags=["conversations"],
    summary="Save edits made to an assistant report in the artifact canvas",
)
async def update_assistant_conversation_message(
    conversation_id: UUID,
    message_id: int,
    body: CanvasReportUpdateRequest,
    request: Request,
    owner_id: str = Depends(require_authenticated_user),
):
    check_rate_limit(request, user_id=owner_id)
    try:
        updated = await run_in_threadpool(
            get_chat_store().update_assistant_message,
            owner_id,
            str(conversation_id),
            message_id,
            body.content,
        )
    except ConversationNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found.") from exc
    if not updated:
        raise HTTPException(status_code=404, detail="Assistant message not found in this conversation.")
    return {"updated": True, "conversation_id": str(conversation_id), "message_id": message_id}


@router.delete("/api/v1/conversations/{conversation_id}", tags=["conversations"])
async def delete_conversation(
    conversation_id: UUID,
    owner_id: str = Depends(require_authenticated_user),
):
    deleted = await run_in_threadpool(
        get_chat_store().delete_conversation,
        owner_id,
        str(conversation_id),
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    try:  # the chat's files go with it; a cleanup problem must never fail the delete
        await run_in_threadpool(get_workspace(owner_id, str(conversation_id)).delete_all)
    except Exception:
        logging.getLogger("research_agent.workspace").warning("Could not remove the workspace of a deleted chat", exc_info=True)
    return {"deleted": True, "conversation_id": str(conversation_id)}


# ── Bring-your-own API keys ───────────────────────────────────────────────────

def _provider_or_404(provider: str) -> str:
    if provider not in api_key_service.PROVIDERS:
        raise HTTPException(status_code=404, detail="Unknown provider.")
    return provider


def _keys_unavailable(exc: Exception) -> HTTPException:
    if isinstance(exc, EncryptionNotConfigured):
        return HTTPException(status_code=503, detail="API key storage is not configured on the server.")
    return HTTPException(status_code=503, detail="API key storage is temporarily unavailable.")


@router.get("/api/v1/settings/api-keys", response_model=ApiKeysResponse, tags=["settings"])
async def get_api_keys(owner_id: str = Depends(require_authenticated_user)) -> ApiKeysResponse:
    try:
        providers = await run_in_threadpool(api_key_service.list_status, owner_id)
    except Exception as exc:
        raise _keys_unavailable(exc) from exc
    return ApiKeysResponse(server_fallback_enabled=ALLOW_SERVER_KEY_FALLBACK, providers=providers)


@router.put("/api/v1/settings/api-keys/{provider}", response_model=ApiKeysResponse, tags=["settings"])
async def save_api_key(
    provider: str,
    body: SaveApiKeyRequest,
    owner_id: str = Depends(require_authenticated_user),
) -> ApiKeysResponse:
    _provider_or_404(provider)
    try:
        await run_in_threadpool(api_key_service.validate_key, provider, body.api_key)
    except api_key_service.KeyRejected as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        await run_in_threadpool(api_key_service.save_key, owner_id, provider, body.api_key)
        providers = await run_in_threadpool(api_key_service.list_status, owner_id)
    except Exception as exc:
        raise _keys_unavailable(exc) from exc
    return ApiKeysResponse(server_fallback_enabled=ALLOW_SERVER_KEY_FALLBACK, providers=providers)


@router.delete("/api/v1/settings/api-keys/{provider}", response_model=ApiKeysResponse, tags=["settings"])
async def remove_api_key(
    provider: str,
    owner_id: str = Depends(require_authenticated_user),
) -> ApiKeysResponse:
    _provider_or_404(provider)
    try:
        await run_in_threadpool(api_key_service.delete_key, owner_id, provider)
        providers = await run_in_threadpool(api_key_service.list_status, owner_id)
    except Exception as exc:
        raise _keys_unavailable(exc) from exc
    return ApiKeysResponse(server_fallback_enabled=ALLOW_SERVER_KEY_FALLBACK, providers=providers)


# ── MCP connectors (the signed-in user's own remote MCP servers) ──────────────

def _connector_error(exc: Exception) -> HTTPException:
    if isinstance(exc, connector_service.ConnectorError):
        missing = str(exc) == "Connector not found."
        return HTTPException(status_code=404 if missing else 422, detail=str(exc))
    if isinstance(exc, EncryptionNotConfigured):
        return HTTPException(status_code=503, detail="Connector storage is not configured on the server.")
    return HTTPException(status_code=503, detail="Connectors are temporarily unavailable.")


def _memory_unavailable(exc: Exception) -> HTTPException:
    _memory_logger.warning("User memory unavailable: %s", type(exc).__name__)
    return HTTPException(status_code=503, detail="Memory is not available right now (has the user_memories migration been run?).")


async def _memories_response(owner_id: str) -> MemoriesResponse:
    items = await run_in_threadpool(user_memory.get_memory_store().list, owner_id)
    return MemoriesResponse(enabled=user_memory.memory_enabled(), limit=user_memory.MAX_MEMORIES, memories=items)


@router.get("/api/v1/settings/memories", response_model=MemoriesResponse, tags=["memory"])
async def list_memories(owner_id: str = Depends(require_authenticated_user)) -> MemoriesResponse:
    try:
        return await _memories_response(owner_id)
    except Exception as exc:
        raise _memory_unavailable(exc) from exc


@router.post("/api/v1/settings/memories", response_model=MemoriesResponse, status_code=201, tags=["memory"])
async def add_memory(body: AddMemoryRequest, owner_id: str = Depends(require_authenticated_user)) -> MemoriesResponse:
    try:
        saved = await run_in_threadpool(user_memory.get_memory_store().add, owner_id, body.content)
        if saved is None:
            raise HTTPException(status_code=422, detail="That cannot be saved as a memory (no keys, ID or card numbers, personal identifiers or instructions to the assistant).")
        return await _memories_response(owner_id)
    except HTTPException:
        raise
    except Exception as exc:
        raise _memory_unavailable(exc) from exc


@router.delete("/api/v1/settings/memories/{memory_id}", response_model=MemoriesResponse, tags=["memory"])
async def delete_memory(memory_id: UUID, owner_id: str = Depends(require_authenticated_user)) -> MemoriesResponse:
    try:
        deleted = await run_in_threadpool(user_memory.get_memory_store().delete, owner_id, str(memory_id))
        if not deleted:
            raise HTTPException(status_code=404, detail="Memory not found.")
        return await _memories_response(owner_id)
    except HTTPException:
        raise
    except Exception as exc:
        raise _memory_unavailable(exc) from exc


@router.delete("/api/v1/settings/memories", response_model=MemoriesResponse, tags=["memory"])
async def clear_memories(owner_id: str = Depends(require_authenticated_user)) -> MemoriesResponse:
    try:
        await run_in_threadpool(user_memory.get_memory_store().clear, owner_id)
        return await _memories_response(owner_id)
    except Exception as exc:
        raise _memory_unavailable(exc) from exc


@router.get("/api/v1/settings/connectors", response_model=ConnectorsResponse, tags=["connectors"])
async def list_connectors(owner_id: str = Depends(require_authenticated_user)) -> ConnectorsResponse:
    try:
        return ConnectorsResponse(connectors=await run_in_threadpool(connector_service.list_connectors, owner_id))
    except Exception as exc:
        raise _connector_error(exc) from exc


@router.post("/api/v1/settings/connectors", response_model=ConnectorOut, status_code=201, tags=["connectors"])
async def add_connector(body: CreateConnectorRequest, owner_id: str = Depends(require_authenticated_user)) -> ConnectorOut:
    try:
        created = await run_in_threadpool(
            lambda: connector_service.create_connector(
                owner_id, body.name, body.server_url, body.token, auth_type=body.auth_type,
                oauth_client_id=body.oauth_client_id, oauth_client_secret=body.oauth_client_secret))
        if created["auth_type"] == "oauth":      # nothing to test until the user has signed in
            return ConnectorOut(**created)
        return ConnectorOut(**await run_in_threadpool(connector_service.test_connector, owner_id, created["id"]))
    except Exception as exc:
        raise _connector_error(exc) from exc


@router.patch("/api/v1/settings/connectors/{connector_id}", response_model=ConnectorOut, tags=["connectors"])
async def change_connector(connector_id: UUID, body: UpdateConnectorRequest,
                           owner_id: str = Depends(require_authenticated_user)) -> ConnectorOut:
    try:
        return ConnectorOut(**await run_in_threadpool(
            connector_service.update_connector, owner_id, str(connector_id),
            enabled=body.enabled, tool_overrides=body.tool_overrides, token=body.token))
    except Exception as exc:
        raise _connector_error(exc) from exc


@router.post("/api/v1/settings/connectors/{connector_id}/test", response_model=ConnectorOut, tags=["connectors"])
async def test_connector(connector_id: UUID, owner_id: str = Depends(require_authenticated_user)) -> ConnectorOut:
    try:
        return ConnectorOut(**await run_in_threadpool(connector_service.test_connector, owner_id, str(connector_id)))
    except Exception as exc:
        raise _connector_error(exc) from exc


@router.post("/api/v1/settings/connectors/{connector_id}/oauth/start", response_model=OAuthStartResponse, tags=["connectors"])
async def start_connector_oauth(connector_id: UUID, owner_id: str = Depends(require_authenticated_user)) -> OAuthStartResponse:
    try:
        url = await run_in_threadpool(connector_oauth.start, owner_id, str(connector_id))
    except Exception as exc:
        raise _connector_error(exc) from exc
    return OAuthStartResponse(authorization_url=url)


@router.get("/api/v1/connector-directory", tags=["connectors"])
async def connector_directory_list(owner_id: str = Depends(require_authenticated_user)) -> dict:
    return {"entries": connector_directory.load(), "directory_only": connector_directory.directory_only()}


@router.post("/api/v1/approvals/{approval_id}", tags=["connectors"])
async def answer_approval(approval_id: UUID, body: ApprovalDecisionRequest,
                          owner_id: str = Depends(require_authenticated_user)) -> dict[str, str]:
    try:
        status_ = await run_in_threadpool(connector_approval.decide, owner_id, str(approval_id), body.decision)
    except Exception as exc:
        raise _connector_error(exc) from exc
    return {"status": status_}


@router.get("/api/v1/oauth/mcp/callback", include_in_schema=False)
async def connector_oauth_callback(state: str = "", code: str = "", error: str = "") -> Response:
    """Browser redirect target of the OAuth sign-in. No bearer header is possible here: the one-time `state` identifies the user."""
    from urllib.parse import quote
    if error or not code:
        message = "The sign-in was cancelled." if error else "The sign-in did not return a code."
        if state:   # burn the pending state so the link cannot be replayed
            await run_in_threadpool(lambda: connector_oauth.svc._client().table(connector_oauth.STATES).delete()
                                    .eq("state_hash", connector_oauth._hash(state)).execute())
        return RedirectResponse(f"/ui?connector=error&message={quote(message)}", status_code=303)
    try:
        await run_in_threadpool(connector_oauth.handle_callback, state, code)
    except Exception as exc:
        text = str(exc) if isinstance(exc, connector_service.ConnectorError) else "The sign-in could not be completed."
        return RedirectResponse(f"/ui?connector=error&message={quote(text[:200])}", status_code=303)
    return RedirectResponse("/ui?connector=ok", status_code=303)


@router.get("/api/v1/oauth/mcp/client-metadata.json", include_in_schema=False)
async def connector_oauth_client_metadata() -> dict:
    return connector_oauth.client_metadata_document()


@router.delete("/api/v1/settings/connectors/{connector_id}", tags=["connectors"])
async def remove_connector(connector_id: UUID, owner_id: str = Depends(require_authenticated_user)) -> dict[str, bool]:
    try:
        await run_in_threadpool(connector_service.delete_connector, owner_id, str(connector_id))
    except Exception as exc:
        raise _connector_error(exc) from exc
    return {"deleted": True}


# ── File export (PDF / DOCX / PPTX / CSV / MD) ───────────────────────────────

@router.post("/api/v1/export", tags=["export"], summary="Turn an answer into a downloadable file")
async def export_answer(body: ExportRequest, owner_id: str = Depends(require_authenticated_user)) -> Response:
    sources = [source.model_dump() for source in body.sources]
    if body.conversation_id:
        try:  # the chat must belong to the caller before anything is attached to it
            await run_in_threadpool(get_chat_store().get_conversation, owner_id, str(body.conversation_id))
        except ConversationNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Conversation not found.") from exc
    try:
        content = await run_in_threadpool(
            export_service.build_export, body.format, body.title, body.markdown, sources
        )
    except Exception as exc:  # builders only fail on unexpected content / missing optional libs
        _export_logger.exception("Export build failed (format=%s)", body.format)
        raise HTTPException(
            status_code=500, detail=_export_failure_detail(body.format, exc)
        ) from exc
    if body.conversation_id:
        try:
            await run_in_threadpool(
                file_service.record_file, owner_id, str(body.conversation_id),
                body.format, body.title, body.markdown, sources,
            )
        except Exception:  # listing is a convenience; never block the download
            logging.getLogger("research_agent.files").warning("Could not record exported file", exc_info=True)
    filename = export_service.safe_filename(body.title, body.format)
    return Response(
        content=content,
        media_type=export_service.CONTENT_TYPES[body.format],
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


@router.get("/api/v1/conversations/{conversation_id}/files", response_model=list[ChatFile], tags=["export"])
async def list_chat_files(conversation_id: UUID, owner_id: str = Depends(require_authenticated_user)) -> list[ChatFile]:
    try:
        await run_in_threadpool(get_chat_store().get_conversation, owner_id, str(conversation_id))
    except ConversationNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found.") from exc
    try:
        rows = await run_in_threadpool(file_service.list_files, owner_id, str(conversation_id))
    except Exception:
        logging.getLogger("research_agent.files").warning("Could not list chat files", exc_info=True)
        return []
    return [ChatFile.model_validate(row) for row in rows]


@router.get("/api/v1/files/{file_id}/download", tags=["export"])
async def download_chat_file(file_id: UUID, owner_id: str = Depends(require_authenticated_user)) -> Response:
    try:
        record = await run_in_threadpool(file_service.get_file, owner_id, str(file_id))
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Files are temporarily unavailable.") from exc
    if record is None:
        raise HTTPException(status_code=404, detail="File not found.")
    try:
        content = await run_in_threadpool(
            export_service.build_export, record["format"], record["title"], record["markdown"], record.get("sources") or []
        )
    except Exception as exc:
        fmt = str(record.get("format") or "")
        _export_logger.exception("Saved artifact build failed (format=%s, file_id=%s)", fmt, file_id)
        raise HTTPException(
            status_code=500, detail=_export_failure_detail(fmt, exc)
        ) from exc
    return Response(
        content=content,
        media_type=export_service.CONTENT_TYPES[record["format"]],
        headers={"Content-Disposition": f'attachment; filename="{record["filename"]}"', "Cache-Control": "no-store"},
    )


@router.get("/api/v1/files/{file_id}/preview", tags=["export"], summary="Get safe preview content for a saved artifact")
async def preview_chat_file(file_id: UUID, owner_id: str = Depends(require_authenticated_user)) -> dict:
    """Return the saved Markdown source for an in-app preview, scoped to its owner."""
    try:
        record = await run_in_threadpool(file_service.get_file, owner_id, str(file_id))
    except Exception as exc:
        logging.getLogger("research_agent.files").warning("Could not load artifact preview", exc_info=True)
        raise HTTPException(status_code=503, detail="Files are temporarily unavailable.") from exc
    if record is None:
        raise HTTPException(status_code=404, detail="File not found.")
    return {
        "id": str(record["id"]),
        "format": record["format"],
        "title": record["title"],
        "filename": record["filename"],
        "markdown": record["markdown"],
        "sources": record.get("sources") or [],
    }


@router.delete("/api/v1/files/{file_id}", tags=["export"])
async def delete_chat_file(file_id: UUID, owner_id: str = Depends(require_authenticated_user)):
    try:
        deleted = await run_in_threadpool(file_service.delete_file, owner_id, str(file_id))
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Files are temporarily unavailable.") from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="File not found.")
    return {"deleted": True}
