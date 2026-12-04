"""Evals always measure the Deep Agent: refused when it cannot run, reported, and a partial run scores as not clean."""
import json

import pytest

pytest.importorskip("langsmith")

import evals.run_eval as run_eval
import evals.target as target
from evals import evaluators
from evals.report import aggregate, render_markdown
from tests.test_eval_harness import offline_env, scripted_agent  # noqa: F401  (offline_env is a pytest fixture)


def test_deep_is_refused_when_the_engine_is_unavailable(monkeypatch, offline_env, capsys):  # noqa: F811
    import app.agents.research.deep.engine as deep

    monkeypatch.setattr(deep, "deep_engine_available", lambda: False)
    monkeypatch.setattr(run_eval, "run_agent", scripted_agent)
    assert run_eval.main(["--offline", "--limit", "1", "--out", str(offline_env)]) == 2
    assert "refusing to run" in capsys.readouterr().err
    assert not list(offline_env.glob("*.json"))


def test_engine_is_recorded_in_the_results(monkeypatch, offline_env):  # noqa: F811
    import app.agents.research.deep.engine as deep

    monkeypatch.setattr(deep, "deep_engine_available", lambda: True)
    monkeypatch.setattr(run_eval, "run_agent", scripted_agent)
    assert run_eval.main(["--offline", "--limit", "2", "--out", str(offline_env), "--variant", "d"]) == 0
    payload = json.loads(next(offline_env.glob("*-d.json")).read_text())
    assert payload["meta"]["research_engine"] == "deep"
    assert "engine `deep`" in (offline_env / "latest.md").read_text()


def test_engine_is_always_deep(monkeypatch, offline_env):  # noqa: F811
    monkeypatch.setattr(run_eval, "run_agent", scripted_agent)
    assert run_eval.main(["--offline", "--limit", "1", "--out", str(offline_env), "--variant", "s"]) == 0
    assert json.loads(next(offline_env.glob("*-s.json")).read_text())["meta"]["research_engine"] == "deep"


def test_target_reports_the_engine_actually_used(monkeypatch):
    monkeypatch.setattr(target, "_run_main_agent_once", lambda *a, **k: {
        "route": "research", "final_response": "Report [Source 1]", "sources": [], "evidence": [],
        "engine_used": "deep_partial"})
    out = target.run_agent({"query": "compare x and y", "research_mode": "deep"})
    assert out["engine_used"] == "deep_partial"


def _scores(outputs):
    return {r["key"]: r["score"] for r in evaluators.deterministic_scores(outputs, {"expected_route": "any"})}


def test_a_partial_run_shows_up_as_not_clean():
    base = {"route": "research", "final_response": "x [Source 1]", "error": None,
            "evidence": [{"url": "https://a.org", "title": "t", "content": "x"}]}
    assert _scores({**base, "engine_used": "deep"})["deep_engine_used"] == 1.0
    assert _scores({**base, "engine_used": "deep_partial"})["deep_engine_used"] == 0.0


def test_report_has_the_new_row():
    rows = [{"key": "a", "category": "c", "scores": {"deep_engine_used": 1.0}, "outputs": {}, "reference": {}},
            {"key": "b", "category": "c", "scores": {"deep_engine_used": 0.0}, "outputs": {}, "reference": {}}]
    assert "Deep engine ran cleanly (no fallback) | 50%" in render_markdown(aggregate(rows), {"variant": "t"})
