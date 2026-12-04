"""One guarded HTTP request path for everything fetched from user-supplied or server-supplied URLs."""
from __future__ import annotations

from typing import Any, Callable

import httpx

from app.services import connector_guard

MAX_BYTES = 1_000_000


class SafeHttpError(RuntimeError):
    """Network-level failure. The message is safe to show to the user."""


def request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    content: bytes | str | None = None,
    data: dict[str, Any] | None = None,
    timeout: float = 20.0,
    max_bytes: int = MAX_BYTES,
    transport: httpx.BaseTransport | None = None,
    resolver: Callable[[str, int], list[str]] | None = None,
    allow_private: bool | None = None,
) -> httpx.Response:
    target = connector_guard.check_url(url, resolver, allow_private)          # raises UnsafeUrl
    address = target.ips[0]
    host_literal = f"[{address}]" if ":" in address else address
    pinned = f"{target.scheme}://{host_literal}:{target.port}{target.path}"
    merged = {"Host": target.host if target.port in (80, 443) else f"{target.host}:{target.port}", **(headers or {})}
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False, transport=transport) as http:
            with http.stream(method, pinned, headers=merged, content=content, data=data,
                             extensions={"sni_hostname": target.host}) as response:
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        raise SafeHttpError("The server response is too large.")
                # iter_bytes() already decompressed the body, so drop the encoding/length headers: left in place, httpx
                # would try to decompress the plain text a second time and fail (real servers such as Notion gzip).
                headers_out = [(k, v) for k, v in response.headers.multi_items()
                               if k.lower() not in {"content-encoding", "content-length", "transfer-encoding"}]
                return httpx.Response(response.status_code, headers=headers_out, content=bytes(body))
    except httpx.TimeoutException as exc:
        raise SafeHttpError("The server took too long to respond.") from exc
    except httpx.HTTPError as exc:
        raise SafeHttpError("Could not reach the server.") from exc
