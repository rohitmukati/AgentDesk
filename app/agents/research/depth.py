"""Search helpers shared by the Deep Agent researchers and the chat assistant's web-search tool."""
import json
import logging
import re
from typing import Any
from urllib.parse import urlparse

from langchain_core.runnables import RunnableConfig

from app.agents.injection_check import sanitize_external_text
from app.agents.research.progress import emit_activity
from app.agents.research.sources import relevant_excerpt
from app.tools.web_search import tavily_search

logger = logging.getLogger("research_agent.depth_research")


def _query_key(query: str) -> str:
    return re.sub(r"\s+", " ", query).strip().casefold()


def _normalise_search_payload(query: str, payload: Any) -> dict[str, Any]:
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (json.JSONDecodeError, TypeError):
            return {"query": query, "results": [], "answer": payload[:2000], "error": ""}

    if not isinstance(payload, dict):
        return {"query": query, "results": [], "answer": str(payload)[:2000], "error": "Unexpected search response format."}

    raw_results = payload.get("results", [])
    normalized_results = []
    if isinstance(raw_results, list):
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            snippet = str(item.get("content", "") or "").strip()
            excerpt = relevant_excerpt(str(item.get("raw_content") or ""), query)
            combined = f"{snippet}\n\n[Page excerpt]\n{excerpt}" if excerpt and snippet else (excerpt or snippet)
            normalized_results.append({
                "title": str(item.get("title", "")).strip()[:500],
                "url": str(item.get("url", "")).strip()[:2000],
                "content": sanitize_external_text(combined.strip())[:7000],
                "score": str(item.get("score", ""))[:50],
                "published_date": str(item.get("published_date", ""))[:80],
            })

    return {
        "query": query,
        "results": normalized_results,
        "answer": sanitize_external_text(str(payload.get("answer", "") or ""))[:3000],
        "error": "",
    }


def _run_one_query(
    query: str,
    config: RunnableConfig | None = None,
    activity_id: str = "search",
    stage: str = "searching",
    attempt: int = 1,
    round_number: int = 0,
) -> dict[str, Any]:
    emit_activity(
        config,
        activity_id=activity_id,
        stage=stage,
        title="Tavily web search",
        detail="Sending a targeted query to Tavily.",
        status="started",
        tool="Tavily Search",
        query=query,
        attempt=attempt,
        round=round_number,
    )
    try:
        payload = tavily_search.invoke({"query": query})
        result = _normalise_search_payload(query, payload)
        results = result.get("results", [])
        domains = set()
        public_results = []
        for item in results:
            url = str(item.get("url", "")).strip()
            try:
                parsed = urlparse(url)
                if parsed.scheme in {"http", "https"} and parsed.hostname:
                    domains.add(parsed.hostname.lower())
                    public_results.append({"title": str(item.get("title", "Untitled result"))[:220], "url": url})
            except (TypeError, ValueError):
                continue
        emit_activity(
            config,
            activity_id=activity_id,
            stage=stage,
            title="Tavily web search",
            detail=f"Collected {len(results)} search results across {len(domains)} domains.",
            status="completed",
            tool="Tavily Search",
            query=query,
            result_count=len(results),
            domain_count=len(domains),
            results=public_results[:5],
            attempt=attempt,
            round=round_number,
        )
        return result
    except Exception as exc:
        logger.exception("Tavily search failed for query %r", query)
        error = f"{type(exc).__name__}: {str(exc)[:400]}"
        emit_activity(
            config,
            activity_id=activity_id,
            stage=stage,
            title="Tavily web search",
            detail="This search failed. The researcher will continue with other available evidence.",
            status="failed",
            tool="Tavily Search",
            query=query,
            result_count=0,
            attempt=attempt,
            round=round_number,
        )
        return {
            "query": query,
            "results": [],
            "answer": "",
            "error": error,
        }
