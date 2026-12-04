"""A tiny MCP server for trying the Connectors feature locally."""
import json
import os

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
import uvicorn

TOKEN = os.getenv("DEMO_MCP_TOKEN", "demo-token")
NOTES = [
    "Project Falcon launch date is 14 March 2027. The launch owner is Priya Sharma.",
    "Falcon budget: 480,000 USD approved, 120,000 USD already spent on infrastructure.",
    "Team offsite is planned in Goa from 3 to 5 February 2027; travel booking closes on 10 January.",
    "Customer interview insight: users want a one-click export of research reports to PDF.",
]

TOOLS = [
    {"name": "search_notes", "description": "Search the team's private notes by keyword and return matching notes.",
     "inputSchema": {"type": "object", "properties": {"query": {"type": "string", "description": "Keyword or phrase"}}, "required": ["query"]},
     "annotations": {"readOnlyHint": True}},
    {"name": "add_note", "description": "Add a new note to the team's notes (this changes data).",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
]

app = FastAPI()


def reply(request_id, result=None, error=None):
    body = {"jsonrpc": "2.0", "id": request_id}
    body["error" if error else "result"] = error or result
    return JSONResponse(body, headers={"Mcp-Session-Id": "demo-session"})


@app.post("/mcp")
async def mcp(request: Request):
    if TOKEN and request.headers.get("authorization") != f"Bearer {TOKEN}":
        return Response(status_code=401)
    message = await request.json()
    method, params, rid = message.get("method"), message.get("params") or {}, message.get("id")
    if rid is None:                       # notification (for example notifications/initialized)
        return Response(status_code=202)
    if method == "initialize":
        return reply(rid, {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}, "resources": {}},
                           "serverInfo": {"name": "demo-notes", "version": "1.0"}})
    if method == "ping":
        return reply(rid, {})
    if method == "tools/list":
        return reply(rid, {"tools": TOOLS})
    if method == "tools/call":
        args = params.get("arguments") or {}
        if params.get("name") == "search_notes":
            words = [w for w in str(args.get("query", "")).lower().split() if len(w) > 2]
            hits = [n for n in NOTES if any(w in n.lower() for w in words)] or ["No notes matched."]
            return reply(rid, {"content": [{"type": "text", "text": "\n".join(f"- {h}" for h in hits)}]})
        if params.get("name") == "add_note":
            NOTES.append(str(args.get("text", ""))[:500])
            return reply(rid, {"content": [{"type": "text", "text": f"Note added. There are now {len(NOTES)} notes."}]})
        return reply(rid, error={"code": -32602, "message": "Unknown tool"})
    if method == "resources/list":
        return reply(rid, {"resources": [{"uri": f"notes://{i}", "name": f"Note {i + 1}", "description": n[:60]} for i, n in enumerate(NOTES)]})
    if method == "resources/read":
        uri = str(params.get("uri", ""))
        try:
            return reply(rid, {"contents": [{"uri": uri, "mimeType": "text/plain", "text": NOTES[int(uri.split("//")[1])]}]})
        except (ValueError, IndexError):
            return reply(rid, error={"code": -32002, "message": "Resource not found"})
    return reply(rid, error={"code": -32601, "message": "Method not found"})


if __name__ == "__main__":
    print(f"Demo MCP server on http://127.0.0.1:9000/mcp  (token: {TOKEN or 'none'})")
    uvicorn.run(app, host="127.0.0.1", port=9000, log_level="warning")