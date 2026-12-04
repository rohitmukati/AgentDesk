import json

from app.agents.research.sources import collect_public_sources, collect_search_evidence, format_evidence, get_research_task, merge_public_sources


class Message:
    def __init__(self, content, message_type):
        self.content = content
        self.type = message_type


def test_extracts_sources_with_snippets_and_deduplicates_urls():
    payload = {
        "query": "StateGraph documentation",
        "results": [
            {"title": "StateGraph API", "url": "https://example.com/stategraph", "content": "A graph over shared state."},
            {"title": "StateGraph API duplicate", "url": "https://example.com/stategraph", "content": "Duplicate."},
        ],
    }
    messages = [
        Message(content="Explain StateGraph", message_type="human"),
        Message(content=json.dumps(payload), message_type="tool"),
    ]
    sources = collect_public_sources(messages)
    assert len(sources) == 1
    assert sources[0]["title"] == "StateGraph API"
    assert sources[0]["url"] == "https://example.com/stategraph"
    assert "shared state" in sources[0]["snippet"]


def test_rejects_non_http_source_urls():
    payload = {"results": [
        {"title": "Unsafe", "url": "javascript:alert(1)", "content": "Not a valid web source."},
        {"title": "Safe", "url": "https://example.com", "content": "A valid source."},
    ]}
    messages = [Message(content=json.dumps(payload), message_type="tool")]
    sources = collect_public_sources(messages)
    assert len(sources) == 1
    assert sources[0]["title"] == "Safe"


def test_internal_evidence_formats_source_url_and_text():
    payload = {"results": [{"title": "Docs", "url": "https://example.com/docs", "content": "Shared state graph."}]}
    messages = [Message(content=json.dumps(payload), message_type="tool")]
    sources = collect_search_evidence(messages)
    formatted = format_evidence(sources)
    assert "Docs" in formatted
    assert "https://example.com/docs" in formatted
    assert "Shared state graph." in formatted


def test_extracts_user_task_as_text():
    assert get_research_task([Message(content="Explain StateGraph", message_type="human")]) == "Explain StateGraph"


def test_merges_sources_across_retries_without_duplicate_urls():
    first_attempt = [{"title": "Docs", "url": "https://example.com/docs", "snippet": "First."}]
    second_attempt = [
        {"title": "Docs duplicate", "url": "https://example.com/docs", "snippet": "Duplicate."},
        {"title": "Other docs", "url": "https://example.com/other", "snippet": "Second."},
    ]
    merged = merge_public_sources(first_attempt, second_attempt)
    assert [source["url"] for source in merged] == [
        "https://example.com/docs",
        "https://example.com/other",
    ]
    assert merged[0]["snippet"] == "First."
