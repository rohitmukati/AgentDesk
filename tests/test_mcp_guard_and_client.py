import json

import httpx
import pytest

from app.services import connector_guard as guard
from app.services.mcp_client import McpError, McpHttpClient

PUBLIC = lambda host, port: ["93.184.216.34"]


@pytest.fixture(autouse=True)
def _strict(monkeypatch):
    monkeypatch.delenv("MCP_ALLOW_PRIVATE_HOSTS", raising=False)


@pytest.mark.parametrize("url", [
    "http://example.com/mcp", "ftp://example.com/", "javascript:alert(1)", "https://user:pw@example.com/",
    "https://127.0.0.1/mcp", "https://[::1]/mcp", "https://10.0.0.5/mcp", "https://192.168.1.1/",
    "https://169.254.169.254/latest/meta-data/", "https://100.64.0.1/", "https://[::ffff:127.0.0.1]/",
    "https://0.0.0.0/", "https://224.0.0.1/", "", "https:///nohost",
])
def test_unsafe_urls_are_rejected(url):
    with pytest.raises(guard.UnsafeUrl):
        guard.check_url(url, PUBLIC)


def test_hostname_resolving_to_private_ip_is_rejected():
    with pytest.raises(guard.UnsafeUrl):
        guard.check_url("https://evil.example/mcp", lambda h, p: ["93.184.216.34", "10.0.0.9"])


def test_public_url_resolves_and_keeps_path():
    target = guard.check_url("https://mcp.example.com/v1/mcp?x=1", PUBLIC)
    assert (target.scheme, target.host, target.port, target.path) == ("https", "mcp.example.com", 443, "/v1/mcp?x=1")


def test_dev_switch_allows_localhost_http(monkeypatch):
    monkeypatch.setenv("MCP_ALLOW_PRIVATE_HOSTS", "true")
    assert guard.check_url("http://127.0.0.1:8765/mcp").port == 8765


def make_server(seen, tools=None, sse=False, call_result=None):
    tools = tools if tools is not None else [
        {"name": "search_notes", "description": "Search", "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}},
         "annotations": {"readOnlyHint": True}},
        {"name": "delete_note", "description": "Delete", "inputSchema": {"type": "object"}},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append((request.url, dict(request.headers), body))
        method = body.get("method")
        if "id" not in body:
            return httpx.Response(202)
        results = {
            "initialize": {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "fake"}},
            "tools/list": {"tools": tools},
            "tools/call": call_result or {"content": [{"type": "text", "text": "found 2 notes"}]},
        }
        reply = {"jsonrpc": "2.0", "id": body["id"], "result": results[method]}
        headers = {"mcp-session-id": "sess-1"} if method == "initialize" else {}
        if sse:
            return httpx.Response(200, headers={**headers, "content-type": "text/event-stream"},
                                  content=f"event: message\ndata: {json.dumps(reply)}\n\n".encode())
        return httpx.Response(200, headers=headers, json=reply)
    return httpx.MockTransport(handler)


@pytest.mark.parametrize("sse", [False, True])
def test_client_lists_and_calls_tools(sse):
    seen = []
    client = McpHttpClient("https://mcp.example.com/mcp", "tok", transport=make_server(seen, sse=sse), resolver=PUBLIC)
    tools = client.list_tools()
    assert [t["name"] for t in tools] == ["search_notes", "delete_note"]
    assert tools[0]["read_only"] is True and tools[1]["read_only"] is False
    text, is_error = client.call_tool("search_notes", {"q": "x"})
    assert text == "found 2 notes" and not is_error
    # pinned to the validated IP, Host header and bearer token set, session id reused, protocol header sent
    url, headers, _ = seen[0]
    assert url.host == "93.184.216.34" and headers["host"] == "mcp.example.com" and headers["authorization"] == "Bearer tok"
    assert seen[-1][1]["mcp-session-id"] == "sess-1" and seen[-1][1]["mcp-protocol-version"] == "2025-06-18"


def test_auth_failure_is_reported_without_leaking():
    transport = httpx.MockTransport(lambda r: httpx.Response(401))
    with pytest.raises(McpError, match="rejected the token"):
        McpHttpClient("https://mcp.example.com/", "bad", transport=transport, resolver=PUBLIC).list_tools()


def test_redirects_are_not_followed():
    transport = httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "http://169.254.169.254/"}))
    with pytest.raises(McpError, match="redirect"):
        McpHttpClient("https://mcp.example.com/", None, transport=transport, resolver=PUBLIC).list_tools()


def test_oversized_response_is_cut_off(monkeypatch):
    from app.services import mcp_client
    monkeypatch.setattr(mcp_client, "MAX_RESPONSE_BYTES", 100)
    transport = httpx.MockTransport(lambda r: httpx.Response(200, content=b"x" * 500))
    with pytest.raises(McpError, match="larger than the .* limit.*MCP_MAX_RESPONSE_BYTES"):
        McpHttpClient("https://mcp.example.com/", None, transport=transport, resolver=PUBLIC).list_tools()


def test_a_large_tool_list_is_accepted_and_huge_schemas_are_cut_down():
    big_description = "d" * 2000
    tools = [{"name": f"tool_{i}", "description": big_description,
              "inputSchema": {"type": "object", "properties": {"q": {"type": "string", "description": "x" * 900}}}}
             for i in range(60)]
    tools.append({"name": "monster", "description": "d", "inputSchema": {"type": "object", "properties": {
        f"p{i}": {"type": "string", "description": "y" * 100} for i in range(400)}}})

    def handler(request):
        body = json.loads(request.content or b"{}")
        if body.get("method") == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}}})
        if body.get("method") == "tools/list":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"tools": tools}})
        return httpx.Response(202)

    client = McpHttpClient("https://mcp.example.com/", None, transport=httpx.MockTransport(handler), resolver=PUBLIC)
    listed = client.list_tools()
    assert len(listed) == 61 and len(listed[0]["description"]) == 1000
    assert listed[-1]["name"] == "monster" and listed[-1]["input_schema"]["properties"] == {}
    assert len(json.dumps(tools)) > 100_000  # far beyond the old 100 KB scale; the old 1 MB cap is not the limit any more


def test_parameter_descriptions_are_shortened_before_they_reach_the_model():
    from app.services.connector_runtime import _clean_schema
    cleaned = _clean_schema({"type": "object", "properties": {"q": {"type": "string", "description": "x" * 900, "enum": list(range(80))}}})
    assert len(cleaned["properties"]["q"]["description"]) == 300 and len(cleaned["properties"]["q"]["enum"]) == 50


def test_dns_rebinding_is_caught_on_the_next_request():
    answers = iter([["93.184.216.34"], ["93.184.216.34"], ["10.0.0.1"]])
    seen = []
    client = McpHttpClient("https://mcp.example.com/", None, transport=make_server(seen), resolver=lambda h, p: next(answers))
    client.initialize()
    with pytest.raises(guard.UnsafeUrl):
        client.call_tool("search_notes", {})
