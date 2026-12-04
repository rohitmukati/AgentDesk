from functools import lru_cache
from typing import Any

from langchain_tavily import TavilySearch

from app.core.request_keys import MissingApiKeyError, current_keys
from app.llm.usage import record_search


@lru_cache(maxsize=256)
def _build(tavily_key: str) -> TavilySearch:
    # include_raw_content lets the agent read the page text, not just the short search snippet.
    return TavilySearch(
        max_results=5,
        topic="general",
        include_raw_content="text",
        tavily_api_key=tavily_key,
    )


class _LazyTavily:
    """Uses the Tavily key of the current request (user's own key, or the server fallback)."""

    def _tool(self) -> TavilySearch:
        key = current_keys().tavily
        if not key:
            raise MissingApiKeyError("Tavily")
        return _build(key)

    def invoke(self, *args: Any, **kwargs: Any) -> Any:
        record_search()
        return self._tool().invoke(*args, **kwargs)

    async def ainvoke(self, *args: Any, **kwargs: Any) -> Any:
        record_search()
        return await self._tool().ainvoke(*args, **kwargs)


tavily_search = _LazyTavily()


@lru_cache(maxsize=256)
def _build_quick(tavily_key: str, topic: str) -> TavilySearch:
    # Chat answers only need the short snippets, so skip the raw page text (faster, far fewer tokens).
    return TavilySearch(max_results=5, topic=topic, include_raw_content=False, tavily_api_key=tavily_key)


def search_available() -> bool:
    return bool(current_keys().tavily)


def quick_search(query: str, topic: str = "general") -> Any:
    """One light web search with the current request's Tavily key. topic: 'general' or 'news'."""
    key = current_keys().tavily
    if not key:
        raise MissingApiKeyError("Tavily")
    record_search()
    return _build_quick(key, "news" if topic == "news" else "general").invoke({"query": query})
