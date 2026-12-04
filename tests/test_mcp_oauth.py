import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.services import mcp_oauth as oauth

AS_META = {"issuer": "https://auth.example.com", "authorization_endpoint": "https://auth.example.com/authorize",
           "token_endpoint": "https://auth.example.com/token", "registration_endpoint": "https://auth.example.com/register",
           "code_challenge_methods_supported": ["S256"]}
PRM = {"resource": "https://mcp.example.com/mcp", "authorization_servers": ["https://auth.example.com"], "scopes_supported": ["a", "b"]}


def scripted(routes):
    calls = []

    def http(method, url, **kw):
        calls.append((method, url, kw))
        hit = routes.get((method, url))
        if hit is None:
            return httpx.Response(404)
        return hit(kw) if callable(hit) else httpx.Response(200, json=hit)
    http.calls = calls
    return http


def test_parse_challenge_and_canonical_resource():
    header = 'Bearer resource_metadata="https://m/x", scope="files:read files:write", error="insufficient_scope"'
    assert oauth.parse_www_authenticate(header) == {"resource_metadata": "https://m/x", "scope": "files:read files:write", "error": "insufficient_scope"}
    assert oauth.canonical_resource("HTTPS://MCP.Example.com/mcp/#frag") == "https://mcp.example.com/mcp"


def test_discovery_from_header_uses_challenge_scope():
    http = scripted({("GET", "https://mcp.example.com/prm"): PRM, ("GET", "https://auth.example.com/.well-known/oauth-authorization-server"): AS_META})
    found = oauth.discover("https://mcp.example.com/mcp", 'Bearer resource_metadata="https://mcp.example.com/prm", scope="files:read"', http)
    assert found.scope == "files:read" and found.resource == "https://mcp.example.com/mcp"


def test_discovery_falls_back_to_well_known_and_scopes_supported():
    http = scripted({("GET", "https://mcp.example.com/.well-known/oauth-protected-resource/mcp"): PRM,
                     ("GET", "https://auth.example.com/.well-known/openid-configuration"): AS_META})
    found = oauth.discover("https://mcp.example.com/mcp", "", http)
    assert found.scope == "a b"
    assert [c[1] for c in http.calls][0].endswith("/oauth-protected-resource/mcp")


def test_issuer_with_path_uses_spec_priority_order():
    issuer_meta = dict(AS_META)
    prm = {**PRM, "authorization_servers": ["https://auth.example.com/tenant1"]}
    http = scripted({("GET", "https://mcp.example.com/.well-known/oauth-protected-resource/mcp"): prm,
                     ("GET", "https://auth.example.com/tenant1/.well-known/openid-configuration"): issuer_meta})
    oauth.discover("https://mcp.example.com/mcp", "", http)
    urls = [c[1] for c in http.calls]
    assert urls[1:] == ["https://auth.example.com/.well-known/oauth-authorization-server/tenant1",
                        "https://auth.example.com/.well-known/openid-configuration/tenant1",
                        "https://auth.example.com/tenant1/.well-known/openid-configuration"]


def test_missing_pkce_or_metadata_is_refused():
    no_pkce = {k: v for k, v in AS_META.items() if k != "code_challenge_methods_supported"}
    http = scripted({("GET", "https://mcp.example.com/.well-known/oauth-protected-resource/mcp"): PRM,
                     ("GET", "https://auth.example.com/.well-known/oauth-authorization-server"): no_pkce})
    with pytest.raises(oauth.OAuthError, match="PKCE"):
        oauth.discover("https://mcp.example.com/mcp", "", http)
    with pytest.raises(oauth.OAuthError, match="protected resource metadata"):
        oauth.discover("https://mcp.example.com/mcp", "", scripted({}))


def discovery(meta=None):
    return oauth.Discovery("https://mcp.example.com/mcp", "https://auth.example.com", meta or AS_META, "a b")


def test_registration_priority():
    pre = oauth.ClientInfo("pre-id", "pre-secret")
    assert oauth.register_client(discovery(), "https://app/cb", scripted({}), preregistered=pre).method == "preregistered"
    cimd_meta = {**AS_META, "client_id_metadata_document_supported": True}
    got = oauth.register_client(discovery(cimd_meta), "https://app/cb", scripted({}), client_metadata_url="https://app/client.json")
    assert (got.client_id, got.method) == ("https://app/client.json", "cimd")
    http = scripted({("POST", "https://auth.example.com/register"): lambda kw: httpx.Response(201, json={"client_id": "dyn-1"})})
    got = oauth.register_client(discovery(), "https://app/cb", http)
    assert (got.client_id, got.method) == ("dyn-1", "dcr")
    body = json.loads(http.calls[0][2]["content"])
    assert body["redirect_uris"] == ["https://app/cb"] and body["token_endpoint_auth_method"] == "none"
    no_reg = {k: v for k, v in AS_META.items() if k != "registration_endpoint"}
    with pytest.raises(oauth.OAuthError, match="pre-registered"):
        oauth.register_client(discovery(no_reg), "https://app/cb", scripted({}))


def test_authorization_url_has_pkce_resource_state_and_scope():
    verifier, challenge = oauth.new_pkce()
    url = oauth.build_authorization_url(discovery(), oauth.ClientInfo("cid"), "https://app/cb", "st8", challenge)
    q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert q["response_type"] == "code" and q["code_challenge_method"] == "S256" and q["code_challenge"] == challenge
    assert q["resource"] == "https://mcp.example.com/mcp" and q["state"] == "st8" and q["scope"] == "a b" and q["redirect_uri"] == "https://app/cb"
    assert len(verifier) >= 43 and verifier != challenge


def test_code_exchange_and_refresh_rotation():
    seen = {}

    def token(kw):
        seen.update(dict(x.split("=") for x in kw["content"].split("&")))
        return httpx.Response(200, json={"access_token": "at-1", "refresh_token": "rt-2", "expires_in": 3600, "scope": "a"})
    http = scripted({("POST", "https://auth.example.com/token"): token})
    tokens = oauth.exchange_code("https://auth.example.com/token", oauth.ClientInfo("cid"), "CODE", "VERIFIER", "https://app/cb", "https://mcp.example.com/mcp", http)
    assert seen["code_verifier"] == "VERIFIER" and seen["grant_type"] == "authorization_code" and seen["client_id"] == "cid"
    assert seen["resource"] == "https%3A%2F%2Fmcp.example.com%2Fmcp"
    assert tokens["access_token"] == "at-1" and tokens["refresh_token"] == "rt-2" and not oauth.is_expired(tokens)
    http2 = scripted({("POST", "https://auth.example.com/token"): lambda kw: httpx.Response(200, json={"access_token": "at-9"})})
    refreshed = oauth.refresh_tokens("https://auth.example.com/token", oauth.ClientInfo("cid"), "rt-2", "https://mcp.example.com/mcp", http2)
    assert refreshed["access_token"] == "at-9" and refreshed["refresh_token"] == "rt-2"   # kept when the server does not rotate


def test_confidential_client_uses_basic_auth_and_errors_are_clean():
    http = scripted({("POST", "https://auth.example.com/token"): lambda kw: httpx.Response(400, json={"error": "invalid_grant"})})
    with pytest.raises(oauth.OAuthError, match="invalid_grant"):
        oauth.refresh_tokens("https://auth.example.com/token", oauth.ClientInfo("cid", "sec"), "rt", "https://m", http)
    assert http.calls[0][2]["headers"]["Authorization"].startswith("Basic ")


def test_expiry_check():
    assert oauth.is_expired({"expires_at": time.time() - 5}) and not oauth.is_expired({"expires_at": None})
    assert oauth.is_expired({"expires_at": time.time() + 30}) and not oauth.is_expired({"expires_at": time.time() + 600})
