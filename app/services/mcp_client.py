"""A small, dependency-light MCP client for remote servers (Streamable HTTP, tools only)."""
from __future__ import annotations

import json
import os
import logging
import threading
from typing import Any, Callable

import httpx

from app.services import safe_http

logger = logging.getLogger("research_agent.mcp")

PROTOCOL_VERSION = "2025-06-18"
def _env_bytes(name: str, default: int) -> int:
    try:
        return min(50_000_000, max(100_000, int(os.getenv(name, default))))
    except (TypeError, ValueError):
        return default


# Real servers can have large tool lists (long descriptions and schemas), so the cap for one reply is generous and
# adjustable. What reaches the model is cut down separately (descriptions, schema size, result length).
MAX_RESPONSE_BYTES = _env_bytes("MCP_MAX_RESPONSE_BYTES", 8_000_000)
MAX_SCHEMA_CHARS = 30_000
MAX_TOOLS = 100
MAX_TOOL_PAGES = 5
CLIENT_INFO = {"name": "research-agent", "version": "1.0"}


class McpError(RuntimeError):
    """A problem talking to the MCP server. The message is safe to show to the user."""


class McpAuthRequired(McpError):
    """HTTP 401/403 from the server. Carries the WWW-Authenticate header for OAuth discovery."""

    def __init__(self, message: str, status: int, www_authenticate: str = ""):
        super().__init__(message)
        self.status = status
        self.www_authenticate = www_authenticate


def _parse_body(response: httpx.Response, request_id: int) -> dict[str, Any]:
    """Find the JSON-RPC reply for request_id in a JSON or SSE response body."""
    content_type = response.headers.get("content-type", "").lower()
    text = response.text
    messages: list[Any] = []
    if "text/event-stream" in content_type:
        for block in text.replace("\r\n", "\n").split("\n\n"):
            data = "\n".join(line[5:].lstrip() for line in block.split("\n") if line.startswith("data:"))
            if data:
                try:
                    messages.append(json.loads(data))
                except json.JSONDecodeError:
                    continue
    else:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise McpError("The server sent a response that is not valid JSON.") from exc
        messages = parsed if isinstance(parsed, list) else [parsed]
    for message in messages:
        if isinstance(message, dict) and message.get("id") == request_id and ("result" in message or "error" in message):
            return message
    raise McpError("The server did not answer the request.")


class McpHttpClient:
    def __init__(
        self,
        url: str,
        token: str | None = None,
        *,
        timeout: float = 20.0,
        transport: httpx.BaseTransport | None = None,
        resolver: Callable[[str, int], list[str]] | None = None,
    ):
        self.url = url
        self._token = token
        self._timeout = timeout
        self._transport = transport
        self._resolver = resolver
        self._session_id: str | None = None
        self._protocol = PROTOCOL_VERSION
        self._next_id = 0
        self._initialized = False
        self.capabilities: dict[str, bool] = {}
        self._lock = threading.Lock()

    # ── transport ────────────────────────────────────────────────────────────
    def _post(self, payload: dict[str, Any]) -> httpx.Response:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": self._protocol,
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        try:   # the URL is re-validated and pinned on EVERY request
            return safe_http.request("POST", self.url, headers=headers, content=json.dumps(payload), timeout=self._timeout,
                                     max_bytes=MAX_RESPONSE_BYTES, transport=self._transport, resolver=self._resolver)
        except safe_http.SafeHttpError as exc:
            if "too large" in str(exc):
                logger.warning("MCP reply to %r exceeded %d bytes", payload.get("method"), MAX_RESPONSE_BYTES)
                raise McpError(f"The server's reply to '{payload.get('method', 'request')}' is larger than the "
                               f"{MAX_RESPONSE_BYTES / 1_000_000:g} MB limit (raise MCP_MAX_RESPONSE_BYTES to allow more).") from exc
            raise McpError(str(exc)) from exc

    def _rpc(self, method: str, params: dict[str, Any] | None = None) -> Any:
        with self._lock:
            self._next_id += 1
            request_id = self._next_id
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            payload["params"] = params
        response = self._post(payload)
        if response.status_code in (401, 403):
            raise McpAuthRequired("The server rejected the token (HTTP %d)." % response.status_code, response.status_code,
                                  response.headers.get("www-authenticate", ""))
        if 300 <= response.status_code < 400:
            raise McpError("The server redirected the request, which is not allowed.")
        if response.status_code >= 400:
            raise McpError("The server returned HTTP %d." % response.status_code)
        if method == "initialize":
            self._session_id = response.headers.get("mcp-session-id") or self._session_id
        message = _parse_body(response, request_id)
        if "error" in message:
            error = message["error"] if isinstance(message["error"], dict) else {}
            raise McpError(f"The server returned an error: {str(error.get('message', 'unknown error'))[:200]}")
        return message.get("result")

    # ── protocol ─────────────────────────────────────────────────────────────
    def initialize(self) -> dict[str, Any]:
        if self._initialized:
            return {}
        result = self._rpc("initialize", {
            "protocolVersion": PROTOCOL_VERSION, "capabilities": {}, "clientInfo": CLIENT_INFO,
        }) or {}
        self._protocol = str(result.get("protocolVersion") or PROTOCOL_VERSION)
        caps = result.get("capabilities") if isinstance(result.get("capabilities"), dict) else {}
        self.capabilities = {"tools": "tools" in caps, "resources": "resources" in caps}
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})  # notification: no reply expected
        self._initialized = True
        return result

    def list_tools(self) -> list[dict[str, Any]]:
        self.initialize()
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(MAX_TOOL_PAGES):
            result = self._rpc("tools/list", {"cursor": cursor} if cursor else {}) or {}
            for tool in result.get("tools", []) or []:
                if isinstance(tool, dict) and tool.get("name"):
                    annotations = tool.get("annotations") if isinstance(tool.get("annotations"), dict) else {}
                    schema = tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict) else {"type": "object", "properties": {}}
                    if len(json.dumps(schema, default=str)) > MAX_SCHEMA_CHARS:   # absurdly large: keep the tool, not the schema
                        schema = {"type": "object", "properties": {}}
                    tools.append({
                        "name": str(tool["name"])[:128],
                        "description": str(tool.get("description") or "")[:1000],
                        "input_schema": schema,
                        "read_only": annotations.get("readOnlyHint") is True,
                    })
            cursor = result.get("nextCursor")
            if not cursor or len(tools) >= MAX_TOOLS:
                break
        return tools[:MAX_TOOLS]

    def list_resources(self, limit: int = 50) -> list[dict[str, str]]:
        self.initialize()
        result = self._rpc("resources/list", {}) or {}
        return [{"uri": str(r["uri"])[:500], "name": str(r.get("name") or r["uri"])[:200],
                 "description": str(r.get("description") or "")[:300]}
                for r in (result.get("resources") or [])[:limit] if isinstance(r, dict) and r.get("uri")]

    def read_resource(self, uri: str) -> str:
        self.initialize()
        result = self._rpc("resources/read", {"uri": uri}) or {}
        parts = []
        for item in result.get("contents", []) or []:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
            elif isinstance(item, dict):
                parts.append(f"[{item.get('mimeType', 'binary')} content omitted]")
        return "\n".join(parts)

    def call_tool(self, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        """Returns (text, is_error)."""
        self.initialize()
        result = self._rpc("tools/call", {"name": name, "arguments": arguments or {}}) or {}
        parts = []
        for item in result.get("content", []) or []:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
            elif isinstance(item, dict):
                parts.append(f"[{item.get('type', 'content')} omitted]")
        if not parts and result.get("structuredContent") is not None:
            parts.append(json.dumps(result["structuredContent"], ensure_ascii=False)[:20000])
        return "\n".join(parts), bool(result.get("isError"))
