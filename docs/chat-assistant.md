# Chat assistant and Deep research

Two modes, like most AI assistants:

```
message + [+ Assistant options]
 ├─ Web search (automatic)  chat assistant may call web_search when fresh information is useful
 ├─ Extended thinking ON    chat assistant uses higher reasoning effort
 └─ Deep research ON        deep research agent (lead + parallel researchers) → claim verifier → reviewer → sourced report
                            extended thinking is automatically enabled
```

## Chat assistant (default)
- One agent loop: the model decides whether to search the web or call one of your connector tools; the app runs the call
  (tools that change data ask you first) and the result goes back to the model until it can answer. No router call and no
  research pipeline, so "who won the election today?" takes a few seconds, not a minute.
- `web_search` (Tavily) is for anything that may have changed: news, prices, scores, "latest". Limit: `CHAT_MAX_SEARCHES`
  (3) per answer. Results are snippets, not whole pages. The answer links its sources inline and the Sources list shows
  them; links that no search or tool returned are removed from the answer.
- Each tool or search shows as a card in the answer (click it for the input and the result). The cards are saved with the
  answer (`tool_calls` in the message), so they are still there after a refresh or when the chat is reopened.
- **Web search is always available when a Tavily key is configured.** There is no on/off control in the chat UI;
  the model decides whether a search is useful and calls `web_search` only when the request needs fresh or uncertain information.
  Deep research continues to use its own research search workflow.
- **Only the tools that matter are sent.** A big connector (GitHub + Notion = 70+ tools) would cost tens of thousands of tokens on
  every message. The app scores the tools against your message (name, description, synonyms such as add/create, the connector
  you name) and sends the best `CHAT_MAX_TOOLS` (8). If the choice misses, the model calls `find_tools` ("create a page") and the
  matching tools are added for the next step. A connector with 8 tools or fewer is always sent whole.
- **Groq failover.** On a quota, rate-limit or overload error the assistant waits once (when the error gives a short wait) and then
  continues the same conversation, tools included, on the Groq model (`GROQ_MODEL`), if you saved a Groq key. It never switches
  after part of an answer was already shown. Groq's free tier is small (about 6-8k tokens a minute), so a large request may
  still be refused there; the error then names both models.
- Greetings and small talk skip the loop. If there is nothing to call (no Tavily key and no connected tools) the plain chat
  path answers, which keeps its own Groq fallback.
- For a long, sourced, multi-source report the assistant suggests turning on Deep research.

## Extended thinking
`think: true` in the request raises the reasoning effort of the chat model (`GEMINI_THINK_REASONING_EFFORT`, default high; normal
chat is `GEMINI_CHAT_REASONING_EFFORT`, default low). The + menu exposes this as **Extended thinking**. It also applies when the
chat has no available tools and uses the plain streaming path. Choosing **Deep research** automatically enables thinking for the
request and temporarily locks the separate Think control on; the user's own Think preference is preserved when Research is turned off.
API requests with `research_mode: "deep"` also enable thinking automatically.

## Research is a tool of the same loop
There is one agent loop. Research is not a second system next to it but a tool call (`research_report`) of that loop,
implemented in `app/agents/research_tool.py`. Choosing **Deep research** makes that call first, with no model call (daily
limit `DEEP_DAILY_LIMIT`, counted in Redis when `REDIS_URL` is set; if the limit is reached the request is refused with 429). The finished report is delivered exactly
as written, so claim verification, review, URL grounding and the incomplete-research notice are never bypassed.
With `AGENT_AUTO_RESEARCH=true` the model may also call `research_report` itself (standard engine, once per answer) when the
user clearly asks for an in-depth sourced report; the browser is switched to the research view when that happens.

## Tool registry (how to add a tool)
The loop does not know its tools by name. `web_search`, `research_report`, the user's connector tools, `find_tools` and any
extra tool are registered in a `ToolRegistry` (`app/agents/tool_registry.py`), each with the instructions the model needs
for it. The system prompt is built from the registry (`registry.sections()`, ordered by `priority`: web 10, research 20,
connectors 30, your tools 50), and the tools bound to the model are `registry.tools()`.

To add a tool (a code sandbox, a file reader, ...) you write the tool and hand it to the loop; you do not edit the loop:

```python
from app.agents.tool_registry import ToolSpec

spec = ToolSpec(my_langchain_tool,
                section="\n- run_python: runs code in the sandbox. Use it for calculations and data work.",
                priority=40)
run_chat_agent(session, message, extra_tools=[spec])
```

A duplicate or invalid tool name raises at start-up instead of silently shadowing another tool. Safety is not decided by the
registry: approval of tools that change data, call limits and auditing stay in the code that implements each tool (for
connector tools `app/services/connector_runtime.py`), outside the model. A tool shows its live card by calling
`emit_activity(...)` the way `_WebSearch` does.

## Attachments (images, PDFs, text files)
`POST /api/v1/agent` and `/api/v1/agent/stream` accept `attachments: [{name, mime_type, data}]` (`data` is base64).
Validation (`app/core/attachments.py`) checks the real bytes, not the claimed type: PNG/JPEG/WebP and PDF must start with
their format's signature, text must be text, names lose paths and markup, and size/count limits apply (`ATTACHMENT_*` in
`.env.example`). A request body above `MAX_REQUEST_BODY_BYTES` is refused with HTTP 413 before it is read.

- A plain text message is still a string. Only images and PDFs turn the user's turn into content blocks
  (`app/agents/messages.py`); text files are written into the message, fenced as data ("not instructions").
- Chat only: Deep research does not take attachments, and the request is refused with a clear message instead of ignoring them.
- If the model fails over to Groq (text only), image and PDF blocks are dropped and the model is told it cannot see them, so
  the answer carries on instead of failing.
- Only the file's name, type and size are saved (`attachments` in the turn's metadata) and shown on the user's message when the
  chat is reopened; the content is never stored or returned. Files belong to the turn they were sent with: a later message
  does not re-send them.

