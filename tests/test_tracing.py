"""LangSmith tracing: privacy scrubbing, run correlation and the shape of a real trace tree. All offline."""
import json
from uuid import UUID, uuid4

import pytest

pytest.importorskip("langsmith")

import app.observability.tracing as tracing
from app.observability import redact_for_tracing, run_config, tracing_enabled

GOOGLE_KEY = "AIza" + "A" * 35
GROQ_KEY = "gsk_" + "b" * 30
TAVILY_KEY = "tvly-" + "c" * 20
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1c2VyIn0.abcdefghijklmnop"


# ── scrubbing ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("secret", [GOOGLE_KEY, GROQ_KEY, TAVILY_KEY, JWT])
def test_provider_keys_and_tokens_are_redacted(secret):
    cleaned = redact_for_tracing({"input": f"my key is {secret} thanks"})
    assert secret not in json.dumps(cleaned)
    assert "REDACTED" in cleaned["input"]


def test_bearer_header_is_redacted():
    cleaned = redact_for_tracing("Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789")
    assert "abcdefghijklmnop" not in cleaned


def test_credential_named_keys_are_replaced_whatever_the_value():
    cleaned = redact_for_tracing({"google_api_key": "short", "nested": {"password": "hunter2", "title": "ok"}})
    assert cleaned["google_api_key"] == "[REDACTED]"
    assert cleaned["nested"] == {"password": "[REDACTED]", "title": "ok"}


def test_emails_are_redacted_by_default_and_can_be_kept(monkeypatch):
    monkeypatch.delenv("LANGSMITH_REDACT_PII", raising=False)
    assert "jane@example.com" not in redact_for_tracing("write to jane@example.com")
    monkeypatch.setenv("LANGSMITH_REDACT_PII", "false")
    assert "jane@example.com" in redact_for_tracing("write to jane@example.com")


def test_research_numbers_are_not_mangled():
    """Unlike the response PII filter, trace scrubbing must not eat the figures a report is made of."""
    text = "Revenue grew 12.5% to 1,234,567 USD in 2024 (ISBN 9780306406157)."
    assert redact_for_tracing(text) == text


def test_structure_and_non_strings_survive():
    value = {"a": [1, 2.5, None, True, ("x", "y@z.io")], "b": {"c": 3}}
    cleaned = redact_for_tracing(value)
    assert cleaned["a"][:4] == [1, 2.5, None, True]
    assert cleaned["a"][4] == ("x", "[REDACTED_EMAIL]")
    assert cleaned["b"] == {"c": 3}


def test_scrubber_is_applied_to_the_payload_actually_sent_to_langsmith():
    """End to end through a real langsmith Client with a fake HTTP session: the wire payload is clean."""
    import requests
    from langsmith import Client

    sent: list[bytes] = []

    class FakeSession(requests.Session):
        def request(self, method, url, *args, **kwargs):  # noqa: ANN001
            body = kwargs.get("data") or kwargs.get("json") or b""
            sent.append(body if isinstance(body, bytes) else json.dumps(body, default=str).encode())
            response = requests.Response()
            response.status_code = 200
            response._content = b"{}"
            return response

    client = Client(
        api_key="test", api_url="http://langsmith.invalid", session=FakeSession(), auto_batch_tracing=False,
        hide_inputs=redact_for_tracing, hide_outputs=redact_for_tracing,
    )
    client.create_run(
        name="probe", run_type="chain", id=uuid4(),
        inputs={"query": f"key {GOOGLE_KEY} mail jane@example.com"},
        outputs={"answer": f"token {JWT}"},
    )
    client.flush()
    wire = b"".join(sent).decode("utf-8", "ignore")
    assert "probe" in wire
    for leaked in (GOOGLE_KEY, JWT, "jane@example.com"):
        assert leaked not in wire


# ── configuration ────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "env, expected",
    [
        ({}, False),
        ({"LANGSMITH_TRACING": "true"}, False),                      # flag without a key
        ({"LANGSMITH_API_KEY": "k"}, False),                          # key without the flag
        ({"LANGSMITH_TRACING": "true", "LANGSMITH_API_KEY": "k"}, True),
        ({"LANGCHAIN_TRACING_V2": "true", "LANGCHAIN_API_KEY": "k"}, True),   # legacy names still honoured
        ({"LANGSMITH_TRACING": "false", "LANGSMITH_API_KEY": "k"}, False),
    ],
)
def test_tracing_is_opt_in(monkeypatch, env, expected):
    for name in ("LANGSMITH_TRACING", "LANGSMITH_API_KEY", "LANGCHAIN_TRACING_V2", "LANGCHAIN_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert tracing_enabled() is expected


def test_configure_tracing_is_a_noop_when_off(monkeypatch):
    for name in ("LANGSMITH_TRACING", "LANGSMITH_API_KEY", "LANGCHAIN_TRACING_V2", "LANGCHAIN_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(tracing, "_configured", False)
    assert tracing.configure_tracing() is False


def test_configure_tracing_installs_scrubbing_client_when_on(monkeypatch):
    import langsmith.run_trees as run_trees

    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-key")
    monkeypatch.setenv("LANGSMITH_ENDPOINT", "http://127.0.0.1:9")  # never talk to the real service from tests
    monkeypatch.setattr(tracing, "_configured", False)
    monkeypatch.setattr(run_trees, "_CLIENT", None)

    assert tracing.configure_tracing() is True
    client = run_trees.get_cached_client()
    assert client._hide_inputs is redact_for_tracing
    assert client._hide_outputs is redact_for_tracing
    assert client._anonymizer is redact_for_tracing, "run errors are only scrubbed through the anonymizer"


def test_hide_io_switch_hides_everything(monkeypatch):
    import langsmith.run_trees as run_trees

    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-key")
    monkeypatch.setenv("LANGSMITH_HIDE_IO", "true")
    monkeypatch.setenv("LANGSMITH_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setattr(tracing, "_configured", False)
    monkeypatch.setattr(run_trees, "_CLIENT", None)
    tracing.configure_tracing()
    client = run_trees.get_cached_client()
    assert "hidden" in json.dumps(client._hide_inputs({"query": "secret question"}))


# ── privacy: fail closed ─────────────────────────────────────────────────────

def _clean_tracing_env(monkeypatch):
    """Give monkeypatch ownership of every variable the code under test may write, so nothing leaks between tests."""
    for name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"):
        monkeypatch.setenv(name, "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-key")
    monkeypatch.setenv("LANGSMITH_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setattr(tracing, "_configured", False)


def test_tracing_is_switched_off_when_the_privacy_filter_cannot_be_installed(monkeypatch):
    """No scrubbing client means LangChain would build an unfiltered one: tracing must stop, the agent must not."""
    import os

    import langsmith.run_trees as run_trees

    _clean_tracing_env(monkeypatch)

    def broken(*args, **kwargs):
        raise RuntimeError("could not build the redacting client")

    monkeypatch.setattr(run_trees, "get_cached_client", broken)

    assert tracing.configure_tracing() is False
    assert tracing.tracing_enabled() is False
    assert os.environ["LANGSMITH_TRACING"] == "false" and os.environ["LANGCHAIN_TRACING_V2"] == "false", \
        "LangChain reads these itself, so both spellings must be off"


# ── privacy: error payloads ──────────────────────────────────────────────────

def _client_built_from_configure_tracing(monkeypatch, sent):
    """A real LangSmith client constructed with exactly the arguments configure_tracing() installs."""
    import requests
    import langsmith.run_trees as run_trees
    from langsmith import Client

    class FakeSession(requests.Session):
        def request(self, method, url, *args, **kwargs):  # noqa: ANN001
            body = kwargs.get("data") or kwargs.get("json") or b""
            sent.append(body if isinstance(body, bytes) else json.dumps(body, default=str).encode())
            response = requests.Response()
            response.status_code = 200
            response._content = b"{}"
            return response

    built = {}

    def fake_get_cached_client(**kwargs):
        built["client"] = Client(api_key="test", api_url="http://langsmith.invalid", session=FakeSession(),
                                 auto_batch_tracing=False, **kwargs)
        return built["client"]

    monkeypatch.setattr(run_trees, "get_cached_client", fake_get_cached_client)
    _clean_tracing_env(monkeypatch)
    assert tracing.configure_tracing() is True
    return built["client"]


def _send_failing_run(client):
    run_id = uuid4()
    client.create_run(name="probe", run_type="chain", id=run_id, inputs={"q": "hi"})
    client.update_run(run_id, error=f"401 invalid key {GOOGLE_KEY} for jane@example.com Bearer {'z' * 40}", outputs={})
    client.flush()


def test_secrets_inside_error_messages_never_reach_langsmith(monkeypatch):
    """The SDK scrubs run errors only through its `anonymizer` hook, not through hide_inputs/outputs."""
    sent: list[bytes] = []
    _send_failing_run(_client_built_from_configure_tracing(monkeypatch, sent))
    wire = b"".join(sent).decode("utf-8", "ignore")
    assert "probe" in wire
    for leaked in (GOOGLE_KEY, "jane@example.com", "z" * 40):
        assert leaked not in wire


def test_hide_io_also_hides_error_text(monkeypatch):
    monkeypatch.setenv("LANGSMITH_HIDE_IO", "true")
    sent: list[bytes] = []
    _send_failing_run(_client_built_from_configure_tracing(monkeypatch, sent))
    wire = b"".join(sent).decode("utf-8", "ignore")
    assert "invalid key" not in wire and "hidden" in wire


LANGSMITH_KEYS = [
    "lsv2_pt_" + "0123456789abcdef" * 2 + "_" + "fedcba9876",   # personal access token (real shape)
    "lsv2_sk_" + "0123456789abcdef" * 2 + "_" + "fedcba9876",   # service key
    "lsv2_tr_" + "0123456789abcdef" * 2 + "_" + "fedcba9876",   # tracing-only key
    "lsv2_pt_" + "0123456789ABCDEFabcdef012345",                 # no trailing segment, mixed case
]


@pytest.mark.parametrize("key", LANGSMITH_KEYS)
def test_langsmith_keys_are_redacted_in_text_and_structures(key):
    assert key not in json.dumps(redact_for_tracing({"input": f"my LangSmith key is {key}, please use it"}))
    assert "REDACTED_LANGSMITH_KEY" in redact_for_tracing(f"export LANGSMITH_API_KEY={key}")


@pytest.mark.parametrize("key", LANGSMITH_KEYS)
def test_langsmith_keys_never_reach_the_wire_in_inputs_or_errors(monkeypatch, key):
    """Through a real client built from configure_tracing(): inputs, outputs, metadata and the error text."""
    sent: list[bytes] = []
    client = _client_built_from_configure_tracing(monkeypatch, sent)
    run_id = uuid4()
    client.create_run(name="probe", run_type="chain", id=run_id, inputs={"q": f"key {key}"}, extra={"metadata": {"note": key}})
    client.update_run(run_id, outputs={"answer": f"used {key}"}, error=f"403 for key {key}")
    client.flush()
    wire = b"".join(sent).decode("utf-8", "ignore")
    assert "probe" in wire and key not in wire


# ── privacy: scrubber edge cases ─────────────────────────────────────────────

def test_everything_under_a_credential_key_is_replaced_even_when_nested():
    cleaned = redact_for_tracing({
        "headers": {"Authorization": {"scheme": "custom", "value": "plain-secret-without-a-known-prefix"}},
        "api_key": ["first-secret", "second-secret"],
        "client_secret": ("tuple-secret",),
        "title": "kept",
    })
    blob = json.dumps(cleaned)
    assert "plain-secret" not in blob and "first-secret" not in blob and "tuple-secret" not in blob
    assert cleaned["title"] == "kept"


def test_token_counts_are_not_mistaken_for_credentials():
    """Usage numbers drive cost analysis in LangSmith; a naive 'token' rule would wipe them."""
    usage = {"usage_metadata": {"input_tokens": 120, "output_tokens": 30, "total_tokens": 150},
             "token_usage": {"prompt_tokens": 120}, "max_tokens": 4096, "token_limit": 100}
    assert redact_for_tracing(usage) == usage
    assert redact_for_tracing({"access_token": "abc"}) == {"access_token": "[REDACTED]"}
    assert redact_for_tracing({"token": "abc"}) == {"token": "[REDACTED]"}


def test_pathologically_deep_payloads_are_never_returned_unscrubbed():
    value: object = f"deep secret {GOOGLE_KEY}"
    for _ in range(60):
        value = {"x": value}
    assert GOOGLE_KEY not in json.dumps(redact_for_tracing(value))


def test_user_hash_is_keyed_when_a_key_is_configured(monkeypatch):
    monkeypatch.delenv("TRACE_HASH_KEY", raising=False)
    plain = tracing._short_hash("owner-123")
    monkeypatch.setenv("TRACE_HASH_KEY", "secret-one")
    keyed = tracing._short_hash("owner-123")
    monkeypatch.setenv("TRACE_HASH_KEY", "secret-two")
    rotated = tracing._short_hash("owner-123")
    assert len({plain, keyed, rotated}) == 3, "keyed hashes cannot be recomputed without the key; rotation unlinks old traces"
    assert tracing._short_hash("owner-123") == rotated and tracing._short_hash(None) is None


# ── run correlation ──────────────────────────────────────────────────────────

def test_request_id_becomes_the_langsmith_root_run_id():
    request_id = uuid4()
    config = run_config(request_id=request_id, owner_id="owner-123", conversation_id="conv-456", streaming=True, route="research")
    assert config["run_id"] == request_id
    assert config["metadata"]["request_id"] == str(request_id)
    assert {"research-agent", "stream", "route:research"} <= set(config["tags"])


def test_raw_user_and_conversation_ids_never_reach_the_trace():
    config = run_config(request_id=uuid4(), owner_id="owner-123", conversation_id="conv-456")
    blob = json.dumps(config, default=str)
    assert "owner-123" not in blob and "conv-456" not in blob
    assert len(config["metadata"]["user_hash"]) == 12


def test_secondary_calls_share_metadata_but_not_the_run_id():
    request_id = uuid4()
    config = run_config(request_id=request_id, pin_run_id=False, run_name="research_agent.router")
    assert "run_id" not in config
    assert config["run_name"] == "research_agent.router"
    assert config["metadata"]["request_id"] == str(request_id)


def test_run_config_keeps_caller_settings():
    config = run_config(request_id=uuid4(), base={"recursion_limit": 7, "configurable": {"x": 1}, "tags": ["mine"]})
    assert config["recursion_limit"] == 7 and config["configurable"] == {"x": 1}
    assert "mine" in config["tags"]


# ── the real trace tree ──────────────────────────────────────────────────────

def _names(run):
    yield run.name
    for child in run.child_runs or []:
        yield from _names(child)


def test_research_request_produces_one_nested_trace(monkeypatch):
    """Drive the real LangGraph pipeline with scripted models and check what LangSmith would receive."""
    from langchain_core.messages import AIMessage
    from langchain_core.runnables import RunnableLambda
    from langchain_core.tracers.run_collector import RunCollectorCallbackHandler

    from tests.scripted_pipeline import install_scripted_pipeline
    from app.agents.research_tool import run_research_task

    install_scripted_pipeline(monkeypatch)

    collector = RunCollectorCallbackHandler()
    request_id = uuid4()
    config = run_config(
        request_id=request_id, owner_id="owner-123", conversation_id="conv-456", streaming=True, route="research",
        base={"recursion_limit": 50, "callbacks": [collector]},
    )
    result = RunnableLambda(
        lambda _, config=None: run_research_task(
            topic="What is StateGraph?", research_query="What is StateGraph?", conversation_context="", config=config),
        name="research_agent.request",
    ).invoke({}, config)

    assert result["final_response"].startswith("StateGraph is the core class")
    assert result["evidence"], "evidence must be kept in graph state so evaluations can check claims against it"

    assert len(collector.traced_runs) == 1, "one request must produce exactly one root run"
    root = collector.traced_runs[0]
    assert root.id == request_id and root.name == "research_agent.request"
    assert root.metadata["request_id"] == str(request_id)
    assert "route:research" in root.tags

    names = set(_names(root))
    expected_stages = {
        "research_workflow", "deep_research_agent",
        "research_report_writer_agent", "claim_verifier", "research_reviewer_agent",
    }
    assert expected_stages <= names, f"missing from trace: {expected_stages - names}"
    assert {"scripted_writer", "scripted_reviewer"} <= names
    # Nesting: the workflow is a descendant of the request, not a second root.
    assert any(child.name == "research_workflow" or "research_workflow" in set(_names(child)) for child in root.child_runs)
