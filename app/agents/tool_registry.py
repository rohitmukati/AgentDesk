"""One place that knows which tools the main agent has and what the system prompt says about them."""
from __future__ import annotations

import re
from collections.abc import Iterator, MutableMapping
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

DEFAULT_PRIORITY = 50
# What Gemini and Groq accept as a function name.
_VALID_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_\-]{0,63}$")


@dataclass(frozen=True)
class ToolSpec:
    """A tool plus the instructions the model needs to use it."""

    tool: Any
    section: str = ""
    section_key: str | None = None
    priority: int = DEFAULT_PRIORITY
    # Optional: returns files (PreparedAttachment) this tool wants the model to look at on its next call, and forgets them.
    # The loop passes them as one more user message, because a tool result itself can only carry text.
    media_source: Callable[[], list] | None = None
    # Returns the sources (dicts with title / url / snippet) this tool collected for the current answer, for example the pages a
    # delegated helper searched. The loop adds them to the answer's sources, so the user sees them next to the answer.
    sources_source: Callable[[], list] | None = None

    @property
    def name(self) -> str:
        return str(self.tool.name)


class ToolRegistry(MutableMapping):
    """Ordered name -> tool map with prompt sections attached."""

    def __init__(self) -> None:
        self._tools: dict[str, Any] = {}
        self._sections: dict[str, tuple[int, int, str]] = {}   # key -> (priority, insertion order, text)
        self._media_sources: list[Callable[[], list]] = []
        self._source_providers: list[Callable[[], list]] = []

    # -- registration -------------------------------------------------------------------------------------------
    def register(self, tool: Any, *, section: str = "", section_key: str | None = None, priority: int = DEFAULT_PRIORITY) -> None:
        """Add a tool (or a ToolSpec). A duplicate or invalid name is an error: it would silently shadow a tool."""
        spec = tool if isinstance(tool, ToolSpec) else ToolSpec(tool, section, section_key, priority)
        name = spec.name
        if not _VALID_NAME.match(name):
            raise ValueError(f"Invalid tool name {name!r}: use letters, digits, '_' or '-' (max 64 characters).")
        if name in self._tools:
            raise ValueError(f"Duplicate tool name {name!r}.")
        self._tools[name] = spec.tool
        if spec.media_source is not None:
            self._media_sources.append(spec.media_source)
        if spec.sources_source is not None:
            self._source_providers.append(spec.sources_source)
        if spec.section.strip():
            self.add_section(spec.section_key or name, spec.section, spec.priority)

    def add_section(self, key: str, text: str, priority: int = DEFAULT_PRIORITY) -> None:
        """Add system-prompt text that does not belong to one tool (for example 'you cannot search the web')."""
        if key not in self._sections and text.strip():
            self._sections[key] = (priority, len(self._sections), text)

    # -- what the loop asks for ----------------------------------------------------------------------------------
    def tools(self) -> list[Any]:
        return list(self._tools.values())

    def take_media(self) -> list:
        """Files tools queued for the model since the last call (images / PDFs to look at). Empties the queues."""
        taken: list = []
        for source in self._media_sources:
            taken.extend(source())
        return taken

    def collected_sources(self) -> list[dict]:
        """Sources the tools collected during this answer (not emptied; the caller merges and de-duplicates them)."""
        collected: list[dict] = []
        for provider in self._source_providers:
            collected.extend(item for item in provider() if isinstance(item, dict) and item.get("url"))
        return collected

    def names(self) -> list[str]:
        return list(self._tools)

    def sections(self) -> list[str]:
        return [text for _, _, text in sorted(self._sections.values(), key=lambda item: (item[0], item[1]))]

    # -- MutableMapping (used by find_tools: `active[name] = tool`) ----------------------------------------------
    def __getitem__(self, name: str) -> Any:
        return self._tools[name]

    def __setitem__(self, name: str, tool: Any) -> None:
        self._tools[name] = tool

    def __delitem__(self, name: str) -> None:
        del self._tools[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._tools)

    def __len__(self) -> int:
        return len(self._tools)
