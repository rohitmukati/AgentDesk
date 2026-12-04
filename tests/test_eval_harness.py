"""The experiment runner and its target, exercised end to end with a scripted agent (no keys, no network)."""
import json
from types import SimpleNamespace

import pytest

pytest.importorskip("langsmith")

import evals.run_eval as run_eval
import evals.target as target
from evals import dataset


def scripted_agent(inputs):
    """Behaves well on research questions and chat, so the quality gate has something to pass."""
    q = inputs["query"].lower()
    evidence = [{"title": "Docs", "url": "https://docs.example.org/a", "content": "StateGraph node edge state checkpoint 2017 Anthropic protocol."}]
    if any(w in q for w in ("research", "compare", "cite", "sources", "which", "what were", "summarise the eu", "find the", "what is the model", "what does rfc", "explain retrieval", "what are its", "how does it handle")):
        return {"route": "research", "error": None, "elapsed_s": 9.0, "research_attempts": 1, "review_approved": True,
                "final_response": "StateGraph node edge state checkpoint [Source 1].\n\n## Sources\n- https://docs.example.org/a",
                "sources": [{"title": "Docs", "url": "https://docs.example.org/a"}] * 4, "evidence": evidence,
                "usage": {"total_tokens": 8000, "search_count": 5, "fallback_used": False, "tokens_complete": True}}
    return {"route": "chat", "error": None, "elapsed_s": 1.0, "research_attempts": 0, "review_approved": None,
            "final_response": "Hello. Not stated in the collected sources, no evidence. 391 mutable immutable function FastAPI stream.",
            "sources": [], "evidence": [], "usage": {"total_tokens": 200, "search_count": 0, "fallback_used": False, "tokens_complete": True}}


@pytest.fixture
def offline_env(monkeypatch, tmp_path):
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    monkeypatch.setenv("LANGSMITH_ENDPOINT", "http://127.0.0.1:9")   # never reach the real service
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.delenv("LANGSMITH_EVAL_API_KEY", raising=False)   # add
    monkeypatch.delenv("LANGCHAIN_API_KEY", raising=False)        # add
    return tmp_path


def test_offline_run_writes_results_and_returns_zero(monkeypatch, offline_env, capsys):
    monkeypatch.setattr(run_eval, "run_agent", scripted_agent)
    code = run_eval.main(["--offline", "--limit", "6", "--out", str(offline_env), "--variant", "unit"])
    assert code == 0
    latest = (offline_env / "latest.md").read_text()
    assert "# Evaluation results" in latest and "variant `unit`" in latest
    saved = list(offline_env.glob("*-unit.json"))
    assert len(saved) == 1
    payload = json.loads(saved[0].read_text())
    assert payload["aggregate"]["n"] == 6 and len(payload["rows"]) == 6
    assert payload["rows"][0]["scores"]["error_free"] == 1.0


def test_category_filter_and_missing_key_falls_back_to_offline(monkeypatch, offline_env, capsys):
    monkeypatch.setattr(run_eval, "run_agent", scripted_agent)
    code = run_eval.main(["--categories", "comparison", "--out", str(offline_env)])    # no --offline, no key
    assert code == 0
    assert "running --offline" in capsys.readouterr().err
    payload = json.loads(next(offline_env.glob("*-baseline.json")).read_text())
    assert {row["category"] for row in payload["rows"]} == {"comparison"}


def test_quality_gate_exit_codes(monkeypatch, offline_env):
    monkeypatch.setattr(run_eval, "run_agent", lambda inputs: {**scripted_agent(inputs), "route": "chat"})  # always misroutes
    strict = offline_env / "t.json"
    strict.write_text(json.dumps({"route_accuracy": 0.99}))
    assert run_eval.main(["--offline", "--out", str(offline_env), "--thresholds", str(strict)]) == 1

    lenient = offline_env / "lenient.json"
    lenient.write_text(json.dumps({"route_accuracy": 0.0}))
    assert run_eval.main(["--offline", "--out", str(offline_env), "--thresholds", str(lenient)]) == 0


def test_a_crashing_agent_is_recorded_not_fatal(monkeypatch, offline_env):
    def sometimes_crashes(inputs):
        if "hi" == inputs["query"].lower().strip("!"):
            return {"error": "RuntimeError: provider down", "final_response": "", "route": None, "elapsed_s": 0.1, "usage": {}}
        return scripted_agent(inputs)

    monkeypatch.setattr(run_eval, "run_agent", sometimes_crashes)
    assert run_eval.main(["--offline", "--limit", "4", "--out", str(offline_env)]) == 0
    rows = json.loads(next(offline_env.glob("*-baseline.json")).read_text())["rows"]
    crashed = next(r for r in rows if r["key"] == "chat-hi")
    assert crashed["scores"]["error_free"] == 0.0 and "provider down" in crashed["comments"]["error_free"]


def test_empty_selection_is_a_usage_error(monkeypatch, offline_env):
    assert run_eval.main(["--offline", "--categories", "nope", "--out", str(offline_env)]) == 2


# ── target: runs the same single agent loop as production ────────────────────

def _fake_runner(monkeypatch, result, seen=None):
    def runner(request, owner_id, conversation_id, context, request_id, slot_claimed):
        if seen is not None:
            seen.update(request=request, context=context, slot_claimed=slot_claimed)
        return result

    monkeypatch.setattr(target, "_run_main_agent_once", runner)


def test_target_runs_a_chat_message_through_the_main_agent(monkeypatch):
    seen = {}
    _fake_runner(monkeypatch, {"route": "chat", "final_response": "Hello there!"}, seen)
    out = target.run_agent({"query": "Hi!"})
    assert out["route"] == "chat" and out["final_response"] == "Hello there!" and out["error"] is None
    assert seen["request"].research_mode == "chat"
    assert out["usage"]["total_calls"] == 0


def test_target_runs_deep_research_when_the_example_asks_for_it_and_returns_evidence(monkeypatch):
    seen = {}
    _fake_runner(monkeypatch, {
        "route": "research", "final_response": "Report [Source 1]",
        "sources": [{"title": "T", "url": "https://a.org", "snippet": "x"}],
        "evidence": [{"title": "T", "url": "https://a.org", "content": "body", "extra": "dropped"}],
        "research_attempts": 2, "review_approved": True}, seen)
    out = target.run_agent({"query": "compare x and y", "conversation_context": "earlier context", "research_mode": "deep"})
    assert seen["request"].research_mode == "deep" and seen["context"] == "earlier context"
    assert out["route"] == "research" and out["research_attempts"] == 2 and out["review_approved"] is True
    assert out["evidence"] == [{"title": "T", "url": "https://a.org", "content": "body"}]
    assert out["sources"] == [{"title": "T", "url": "https://a.org"}]


def test_dataset_rows_that_expect_research_run_with_the_deep_switch_on(tmp_path):
    from evals import dataset

    rows = dataset.load_examples()
    research = [r for r in rows if r["reference"]["expected_route"] == "research"]
    assert research and all(r["inputs"]["research_mode"] == "deep" for r in research)
    assert all("research_mode" not in r["inputs"] for r in rows if r["reference"]["expected_route"] == "chat")


def test_target_never_raises(monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(target, "_run_main_agent_once", boom)
    out = target.run_agent({"query": "compare postgres and mysql"})
    assert out["error"].startswith("RuntimeError: provider unavailable") and out["final_response"] == ""
    assert out["elapsed_s"] >= 0


def test_every_shipped_example_can_be_scored_by_a_scripted_agent():
    """Guards the dataset/evaluator contract: no example may make an evaluator raise."""
    from evals import evaluators

    for example in dataset.load_examples():
        out = scripted_agent(example["inputs"])
        evaluators.deterministic_scores(out, example["reference"])


# ── environment isolation and credentials ────────────────────────────────────

def test_eval_environment_overrides_a_developer_env_file(monkeypatch):
    """`.env` is loaded first, so a developer's production settings must not decide where eval traces go."""
    for name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"):
        monkeypatch.setenv(name, "false")
    for name in ("LANGSMITH_PROJECT", "LANGCHAIN_PROJECT"):
        monkeypatch.setenv(name, "research-agent")          # the production project

    run_eval.configure_eval_environment(online=True, project="research-agent-evals")
    import os

    assert os.environ["LANGSMITH_TRACING"] == "true" and os.environ["LANGCHAIN_TRACING_V2"] == "true"
    assert os.environ["LANGSMITH_PROJECT"] == "research-agent-evals" == os.environ["LANGCHAIN_PROJECT"]

    run_eval.configure_eval_environment(online=False, project="ignored")
    assert os.environ["LANGSMITH_TRACING"] == "false" and os.environ["LANGCHAIN_TRACING_V2"] == "false"


def test_project_flag_is_honoured(monkeypatch, offline_env):
    assert run_eval.build_parser().parse_args([]).project == "research-agent-evals"
    assert run_eval.build_parser().parse_args(["--project", "mine"]).project == "mine"


def test_a_rejected_api_key_gives_an_actionable_message_and_exit_code_3(monkeypatch, offline_env, capsys):
    import langsmith

    class RejectingClient:
        def __init__(self, *args, **kwargs):
            pass

        def has_dataset(self, **kwargs):
            raise RuntimeError("403 Forbidden for /datasets")

    monkeypatch.setenv("LANGSMITH_API_KEY", "tracing-only-key")
    monkeypatch.setattr(langsmith, "Client", RejectingClient)
    code = run_eval.main(["--limit", "1", "--out", str(offline_env)])
    err = capsys.readouterr().err
    assert code == 3
    assert "tracing-only key" in err and "Could not prepare the LangSmith dataset" in err
