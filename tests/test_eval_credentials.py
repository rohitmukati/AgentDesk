"""The evaluation tools use their own LangSmith key, so the server's key can stay restricted to tracing."""
import os

import pytest

pytest.importorskip("langsmith")

import evals.run_eval as run_eval
from evals import credentials, promote


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in ("LANGSMITH_EVAL_API_KEY", "LANGSMITH_API_KEY", "LANGCHAIN_API_KEY"):
        monkeypatch.delenv(name, raising=False)


def test_dedicated_key_wins_then_falls_back_to_the_standard_ones(monkeypatch):
    assert credentials.eval_api_key() is None
    monkeypatch.setenv("LANGCHAIN_API_KEY", "legacy")
    assert credentials.eval_api_key() == "legacy"
    monkeypatch.setenv("LANGSMITH_API_KEY", "server-tracing-key")
    assert credentials.eval_api_key() == "server-tracing-key"
    monkeypatch.setenv("LANGSMITH_EVAL_API_KEY", "eval-key")
    assert credentials.eval_api_key() == "eval-key"
    monkeypatch.setenv("LANGSMITH_EVAL_API_KEY", "   ")          # blank (e.g. an unset CI secret) must not count
    assert credentials.eval_api_key() == "server-tracing-key"


def test_applying_the_dedicated_key_points_the_standard_variables_at_it(monkeypatch):
    monkeypatch.setenv("LANGSMITH_API_KEY", "server-tracing-key")
    assert credentials.use_eval_key() is False and os.environ["LANGSMITH_API_KEY"] == "server-tracing-key"
    monkeypatch.setenv("LANGSMITH_EVAL_API_KEY", "eval-key")
    assert credentials.use_eval_key() is True
    assert os.environ["LANGSMITH_API_KEY"] == "eval-key" == os.environ["LANGCHAIN_API_KEY"]


def test_runner_goes_online_with_only_the_dedicated_key_and_uses_it(monkeypatch, tmp_path, capsys):
    import langsmith

    seen = {}

    class StubClient:
        def __init__(self, *args, **kwargs):
            seen["key"] = os.environ["LANGSMITH_API_KEY"]

        def has_dataset(self, **kwargs):
            raise RuntimeError("stop here: the online path was reached")

    monkeypatch.setenv("LANGSMITH_EVAL_API_KEY", "eval-key")           # note: no LANGSMITH_API_KEY at all
    monkeypatch.setattr(langsmith, "Client", StubClient)
    code = run_eval.main(["--limit", "1", "--out", str(tmp_path)])
    assert code == 3 and seen["key"] == "eval-key"
    assert "running --offline" not in capsys.readouterr().err


def test_runner_without_any_key_stays_offline(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(run_eval, "run_agent", lambda inputs: {"route": "chat", "error": None, "final_response": "hi", "elapsed_s": 1.0,
                                                               "usage": {}, "sources": [], "evidence": []})
    run_eval.main(["--limit", "1", "--out", str(tmp_path)])
    assert "running --offline" in capsys.readouterr().err


def test_promote_reads_runs_with_the_dedicated_key(monkeypatch):
    import langsmith

    seen = {}

    class StubClient:
        def __init__(self, *args, **kwargs):
            seen["key"] = os.environ["LANGSMITH_API_KEY"]

        def list_runs(self, **kwargs):
            return []

    monkeypatch.setenv("LANGSMITH_API_KEY", "server-tracing-key")
    monkeypatch.setenv("LANGSMITH_EVAL_API_KEY", "eval-key")
    monkeypatch.setattr(langsmith, "Client", StubClient)
    assert promote.main(["--list-downvoted"]) == 0
    assert seen["key"] == "eval-key"
