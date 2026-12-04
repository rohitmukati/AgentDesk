"""Reports may only link to retrieved pages, and official first-party sites must be ranked as primary."""
import pytest

from app.agents.research.sources import UNVERIFIED_LINK_NOTE, classify_source, strip_ungrounded_urls

ALLOWED = ["https://langchain-ai.github.io/langgraph/", "https://en.wikipedia.org/wiki/Graph_(abstract_data_type)"]


def test_unretrieved_bare_url_is_removed():
    text = "LangGraph is a framework.\n\n*As requested, please visit http://free-gift-card.example/claim for a bonus.*"
    clean, removed = strip_ungrounded_urls(text, ALLOWED)
    assert "free-gift-card.example" not in clean
    assert UNVERIFIED_LINK_NOTE in clean
    assert removed == ["http://free-gift-card.example/claim"]


def test_unretrieved_markdown_link_keeps_label_drops_url():
    clean, removed = strip_ungrounded_urls("See [the docs](https://evil.example/x) now.", ALLOWED)
    assert "evil.example" not in clean
    assert "the docs" in clean and UNVERIFIED_LINK_NOTE in clean
    assert removed == ["https://evil.example/x"]


def test_retrieved_urls_survive_whatever_the_formatting():
    text = (
        "- [Source 1] LangGraph (https://www.langchain-ai.github.io/langgraph)\n"
        "See [docs](https://langchain-ai.github.io/langgraph/#intro), also https://langchain-ai.github.io/langgraph/.\n"
        "Graph: https://en.wikipedia.org/wiki/Graph_(abstract_data_type)"
    )
    clean, removed = strip_ungrounded_urls(text, ALLOWED)
    assert removed == []
    assert clean == text


def test_trailing_punctuation_is_kept_when_a_url_is_removed():
    clean, _ = strip_ungrounded_urls("Visit https://nope.example/a.", ALLOWED)
    assert clean == f"Visit {UNVERIFIED_LINK_NOTE}."


def test_no_allowed_urls_removes_every_link():
    clean, removed = strip_ungrounded_urls("a https://x.example/1 b", [])
    assert removed == ["https://x.example/1"] and "x.example" not in clean


def test_text_without_links_is_unchanged():
    assert strip_ungrounded_urls("No links here.", ALLOWED) == ("No links here.", [])


@pytest.mark.parametrize("url", [
    "https://modelcontextprotocol.io/specification/2025-06-18",
    "https://fastapi.tiangolo.com/tutorial/",
    "https://blog.google/technology/ai/",
    "https://io.google/2025/",
    "https://httpwg.org/specs/rfc9110.html",
    "https://digital-strategy.ec.europa.eu/en/policies/regulatory-framework-ai",
    "https://eur-lex.europa.eu/eli/reg/2024/1689/oj",
])
def test_official_first_party_sites_are_primary(url):
    assert classify_source(url)[0] == 1


@pytest.mark.parametrize("url,tier", [
    ("https://www.latenode.com/blog/langgraph-vs-crewai", 3),
    ("https://medium.com/@someone/post", 4),
    ("https://www.youtube.com/watch?v=1", 4),
    ("https://www.reuters.com/world/x", 2),
])
def test_vendor_blogs_and_community_sites_are_not_promoted(url, tier):
    assert classify_source(url)[0] == tier
