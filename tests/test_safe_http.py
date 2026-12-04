import gzip
import json
import zlib

import httpx
import pytest

from app.services import mcp_oauth, safe_http

PUBLIC = lambda host, port: ["93.184.216.34"]  # noqa: E731


def serve(body: bytes, encoding: str | None):
    headers = {"content-type": "application/json"}
    if encoding:
        headers["content-encoding"] = encoding
    return httpx.MockTransport(lambda request: httpx.Response(200, headers=headers, content=body))


@pytest.mark.parametrize("encoding,pack", [(None, lambda b: b), ("gzip", gzip.compress), ("deflate", zlib.compress)])
def test_compressed_and_plain_responses_are_readable(encoding, pack):
    payload = {"authorization_servers": ["https://auth.example.com"]}
    response = safe_http.request(
        "GET", "https://mcp.example.com/.well-known/oauth-protected-resource",
        transport=serve(pack(json.dumps(payload).encode()), encoding), resolver=PUBLIC,
    )
    assert response.json() == payload
    assert "content-encoding" not in response.headers


def test_oauth_discovery_works_when_the_server_gzips_its_metadata():
    prm = {"resource": "https://mcp.example.com", "authorization_servers": ["https://auth.example.com"]}
    meta = {"authorization_endpoint": "https://auth.example.com/authorize", "token_endpoint": "https://auth.example.com/token",
            "registration_endpoint": "https://auth.example.com/register", "code_challenge_methods_supported": ["S256"]}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        data = prm if "oauth-protected-resource" in path else meta if "oauth-authorization-server" in path else None
        if data is None:
            return httpx.Response(404)
        return httpx.Response(200, headers={"content-type": "application/json", "content-encoding": "gzip"},
                              content=gzip.compress(json.dumps(data).encode()))

    def http(method, url, **kwargs):
        return safe_http.request(method, url, transport=httpx.MockTransport(handler), resolver=PUBLIC, **kwargs)

    found = mcp_oauth.discover("https://mcp.example.com/mcp", "", http)
    assert found.authorization_server == "https://auth.example.com" and found.metadata["token_endpoint"].endswith("/token")
