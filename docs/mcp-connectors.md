# MCP connectors

Users connect their own **remote MCP servers** (account menu → Connectors). Research then uses those tools and documents as
an extra evidence source. Everything is per user: a connector is stored with its `owner_id`, loaded only for that user's
request, and dropped when the request ends.

## Setup
1. Run `docs/mcp_connectors_schema.sql` once in the Supabase SQL editor. (Already ran an earlier version? Run
   `docs/mcp_connectors_migration_001.sql` instead.) It creates `mcp_connectors`, `mcp_oauth_states`, `mcp_approvals`, `mcp_audit`.
2. `API_KEY_ENCRYPTION_KEY` must be set (tokens use the same Fernet encryption as the provider keys).
3. For OAuth set `PUBLIC_BASE_URL` to the address users open the app at (e.g. `https://agent.example.com`, or
   `http://localhost:8000` in development). The OAuth callback is `PUBLIC_BASE_URL/api/v1/oauth/mcp/callback`.
4. Optional settings are in `.env.example` (`MCP_*`).

## Sign-in types
| Type | Use for |
|---|---|
| No sign-in needed | public or network-protected servers |
| Access token | servers that accept a bearer / API token (stored encrypted, only a 4-character hint is ever shown) |
| Sign in with OAuth | servers that require OAuth 2.1 (MCP authorization spec 2025-11-25) |

**OAuth flow** (`app/services/mcp_oauth.py`, `connector_oauth.py`): probe the server without a token → read the 401
`WWW-Authenticate` challenge → Protected Resource Metadata (header URL, then the two well-known URIs) → authorization
server metadata (RFC 8414 / OpenID discovery in the spec's priority order) → refuse servers without PKCE `S256` → register
the client (pre-registered client ID if you entered one, else a Client ID Metadata Document when the app is served over
https and the server supports it, else Dynamic Client Registration) → authorization code flow with PKCE, a single-use
10-minute `state` (stored hashed in the database) and the RFC 8707 `resource` parameter → tokens stored encrypted, refreshed
automatically before expiry (rotated refresh tokens are saved). When a refresh fails the connector shows **Reconnect**.

## How a request uses connectors
See also `docs/chat-assistant.md`. In the chat window there are two modes, like most assistants:

```
chat (default)   one assistant loop with the user's tools: model asks for a tool → app runs it (writes need approval)
                 → result goes back → model answers or calls the next tool (max 6 rounds, 4 calls per round)
                 no router detour, no long report: "add a note" just adds the note; web_search is automatically available when configured
research         only when Deep research is chosen in the + menu (or the model delegates to it, with AGENT_AUTO_RESEARCH=true):
                 standard engine: planned web searches → connector step → gap analyst → writer → verifier → reviewer
                 deep engine:     researcher workers get the same tools next to web_search
```
- Greetings and small talk never start the tool loop. A user with no connectors gets exactly the old chat path.
- The assistant itself knows what tools the user has, so "my notes", "add / create / send ..." stay in chat, and research
  starts only through the Deep Research switch (or the model's own delegation when `AGENT_AUTO_RESEARCH=true`).
- API calls without a chat window (`/api/v1/agent`, no streaming) have no approval card, so they keep the old behaviour:
  questions about the user's data go to research, and tools that change data are skipped.
- Every tool call shows as a card in the answer (like Claude): `Used add_note · My-server · 1.2s`, collapsed by default; click it
  to see the input and the result. A call that needs approval shows `Waiting for your OK to use add_note` and the Allow /
  Always allow / Deny banner above the message box; approval and call are one card. The cards are saved with the answer, so they
  are still there when the chat is reopened.
- The chat assistant can also search the web (`web_search`); for a long sourced report turn on Deep research.
- Safety is enforced by the app, not the model: per-user tool policy, approval, call limits, auditing and the SSRF guard.

Connector results have no URL, so the writer sees them as evidence without a link and they are never turned into citation
links. Limits: 12 calls per request, 300 per user per hour (`MCP_MAX_CALLS_PER_HOUR`, shared across workers when `REDIS_URL` is set), 6000 characters
per result. If a server supports MCP **resources**, two extra tools (`list_resources`, `read_resource`) are offered.

## Big servers
Some servers (for example Higgsfield or GitHub) have very long tool lists. The reply cap is 8 MB (`MCP_MAX_RESPONSE_BYTES`),
tool descriptions are cut to 1000 characters and parameter descriptions to 300, and a schema over 30,000 characters is
replaced by an empty one (the tool stays, its parameters are not described). The chat assistant does not send every enabled
tool: for each message it sends the 8 best matches (`CHAT_MAX_TOOLS`) plus a `find_tools` helper the model uses when it needs
another tool. Deep research still receives all enabled tools, so after pressing Test choose **None** or **Read-only** and
tick only the few tools you need.

## Turning things on and off
- **On** (checkbox next to Test): switches a whole connector off or on for chat and research without removing it, so its
  sign-in, token and tool choices are kept.
- **Tools: Read-only / All / None**: sets all tools of a connector at once. *All* also turns on tools that change data;
  they still ask before every call. Fewer tools means fewer tokens per request, so keep only what you need.

## Tools that can change data
Tools marked `readOnlyHint` run freely. Any other tool is **off** until the user turns it on, and then asks **before every
call**: the chat shows the tool name and the exact arguments with **Allow once / Always allow / Deny**. No answer within
`MCP_APPROVAL_TIMEOUT_SECONDS` (120) counts as Deny. The answer goes through the database, so it works with several server
processes. Toggling the tool off and on resets "Always allow". Requests that are not interactive (no chat window) never run
such tools.

## Directory
`app/data/connector_directory.json` (or `MCP_DIRECTORY_FILE`) lists servers users can add with one click; see
`docs/connector_directory.example.json` for the format. **The shipped list is empty** because server addresses must be
verified by you. With `MCP_DIRECTORY_ONLY=true` users can only add servers from the list (recommended for shared deployments).

## Security model
* **SSRF** (`connector_guard.py`, `safe_http.py`): https only, no credentials in the URL, every resolved IP must be public
  (private, loopback, link-local, CGNAT, multicast and IPv4-mapped IPv6 are refused), re-checked on every request and the
  connection goes to the validated IP (DNS rebinding), redirects are never followed, responses are capped at 1 MB. The same
  path is used for OAuth discovery, registration and token requests.
* **Tokens** are encrypted at rest, never returned by the API, sent only to the connector they belong to, never logged.
* **Least privilege**: only the signed-in user's enabled tools are visible to the model; write tools need approval.
* **Untrusted data**: results go through the injection sanitiser and are marked as data.
* **Audit**: every call is logged (`connector_call ...`) and stored in `mcp_audit` (argument names only, never values).
* **Sign-in URLs**: the browser only follows an authorization URL that is https (or loopback in development).

## Not included / limits
* Stdio (local process) servers: a hosted app must not start user-defined commands.
* Only `initialize`, `tools/list`, `tools/call`, `resources/list`, `resources/read` over Streamable HTTP (JSON or SSE replies).
  No prompts, no server-initiated requests, no `list_changed` push: the client keeps no open connection, so use **Test** to
  refresh a connector's tool list.
* Scope step-up (`insufficient_scope`) is reported as an error; the user reconnects. Tokens are not revoked at the provider
  when a connector is removed.
* Team/organization-wide connectors (the `scope` column is reserved for them).
* The hourly call cap is counted in Redis when `REDIS_URL` is set, otherwise per server process.
* Not yet tested against a real third-party server: tests use scripted fake servers.
