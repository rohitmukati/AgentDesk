"""Pick the few connector tools that matter for one request, so the model is not sent every tool every time."""
from __future__ import annotations

import math
import os
import re
from typing import Any

from langchain_core.tools import StructuredTool

DEFAULT_MAX_TOOLS = 8
FIND_TOOLS_NAME = "find_tools"

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset("""the and for with from that this have has are was were will would can could you your please into onto about
what when where which who whom how why all any some more most just also then than them they their there here not but out
get got let make give show tell need want like use using one two its it's mere meri mera aur hai hain kya ko ke ki ka se
par pe me mein karo kar kro do dena dedo bata batao""".split())

# Words people use for the same action as a tool's name ("add a note" should find a tool called create_note).
_SYNONYMS = {
    "add": ("create", "append", "insert", "new", "write"), "make": ("create", "new"), "new": ("create",),
    "write": ("create", "update", "append"), "save": ("create", "update"), "put": ("create", "update", "append"),
    "edit": ("update", "modify"), "change": ("update", "modify"), "modify": ("update",), "rename": ("update",),
    "remove": ("delete",), "erase": ("delete",), "find": ("search", "list", "get", "query"), "look": ("search", "get"),
    "lookup": ("search", "get"), "show": ("get", "list", "read", "fetch"), "read": ("get", "fetch", "view"),
    "open": ("get", "fetch", "view"), "see": ("get", "list", "read"), "check": ("get", "list", "search"),
    "send": ("create", "post", "comment"), "reply": ("comment", "create"), "list": ("search", "get"),
    "bana": ("create",), "banao": ("create",), "likho": ("create", "write"), "dhundo": ("search",), "dikhao": ("get", "list"),
    "hatao": ("delete",), "badlo": ("update",),
}


def max_tools() -> int:
    try:
        return max(2, int(os.getenv("CHAT_MAX_TOOLS", str(DEFAULT_MAX_TOOLS))))
    except ValueError:
        return DEFAULT_MAX_TOOLS


def _stem(word: str) -> str:
    for suffix in ("ing", "es", "ed", "s"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def _tokens(text: str) -> list[str]:
    words = _WORD.findall(text.lower().replace("_", " "))
    return [_stem(w) for w in words if len(w) >= 2 and w not in _STOP]


def _expand(tokens: list[str]) -> set[str]:
    out = set(tokens)
    for token in tokens:
        out.update(_stem(s) for s in _SYNONYMS.get(token, ()))
    return out


def _tool_tokens(tool: StructuredTool) -> tuple[set[str], set[str]]:
    """(tokens of the tool's name, tokens of its description). The name counts for more."""
    name = tool.name.split("_", 1)[1] if re.match(r"^c\d+_", tool.name) else tool.name
    return set(_tokens(name)), set(_tokens(tool.description or ""))


def select_tools(tools: list[StructuredTool], query: str, limit: int | None = None) -> tuple[list[StructuredTool], list[StructuredTool]]:
    """Split tools into (selected, rest)."""
    limit = limit or max_tools()
    if len(tools) <= limit:
        return list(tools), []
    wanted = _tokens(query)
    expanded = _expand(wanted)
    if not expanded:
        return [], list(tools)
    parts = [_tool_tokens(tool) for tool in tools]
    doc_freq: dict[str, int] = {}
    for names, descs in parts:
        for token in names | descs:
            doc_freq[token] = doc_freq.get(token, 0) + 1
    total = len(tools)

    def idf(token: str) -> float:
        return math.log(1 + total / (1 + doc_freq.get(token, 0)))

    scored: list[tuple[float, int]] = []
    for index, (tool, (names, descs)) in enumerate(zip(tools, parts)):
        score = 0.0
        for token in expanded:
            weight = 1.0 if token in wanted else 0.6          # a synonym counts a bit less than the user's own word
            if token in names:
                score += 3 * weight * idf(token)
            elif token in descs:
                score += weight * idf(token)
        connector = re.match(r"^\[([^\]]+)\]", tool.description or "")
        if connector and any(t in wanted for t in _tokens(connector.group(1))):
            score += 2.0
        if score > 0:
            scored.append((score, index))
    scored.sort(key=lambda item: (-item[0], item[1]))
    chosen = {index for _, index in scored[:limit]}
    return [t for i, t in enumerate(tools) if i in chosen], [t for i, t in enumerate(tools) if i not in chosen]


def find_tools_tool(rest: list[StructuredTool], active: dict[str, StructuredTool], limit: int | None = None) -> StructuredTool:
    """The meta tool: look up more connector tools by what they do. Found tools join `active` for the next model call."""
    limit = limit or max_tools()

    def find_tools(query: str) -> str:
        """Find more of the user's connected tools by describing what you need (for example "create a page" or "list issues")."""
        pool = [t for t in rest if t.name not in active]
        if not pool:
            return "There are no more connected tools to find."
        found, _ = select_tools(pool, query, limit=min(limit, 5))
        if not found:
            names = ", ".join(t.name for t in pool[:40])
            return ("No connected tool matches those words. Other tools you can ask for by name: " + names +
                    ". If none fits, tell the user the tool may be turned off in Connectors.")
        for tool in found:
            active[tool.name] = tool
        return "Now available: " + "; ".join(f"{t.name} - {(t.description or '')[:120]}" for t in found) + ". Call the one you need."

    return StructuredTool.from_function(find_tools, name=FIND_TOOLS_NAME)
