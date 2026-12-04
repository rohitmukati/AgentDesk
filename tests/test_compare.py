import json

from evals import compare


def run(variant, model, metrics, summary=None):
    return {"meta": {"variant": variant, "main_model": model},
            "aggregate": {"metrics": metrics, "summary": summary or {}, "counts": {}, "n": 10}}


A = run("baseline", "flash-lite", {"citation_validity": 0.96, "route_accuracy": 0.9, "latency_s": 40.0, "total_tokens": 9000.0},
        {"hard_pass_rate": 0.80, "latency_p95_s": 75.0})
B = run("pro", "pro", {"citation_validity": 0.99, "route_accuracy": 0.8, "latency_s": 55.0, "total_tokens": 12000.0},
        {"hard_pass_rate": 0.85, "latency_p95_s": 120.0})


def test_changes_and_regressions_are_reported():
    rows, regressions = compare.compare(A, B)
    by_key = {r["key"]: r for r in rows}
    assert round(by_key["citation_validity"]["delta"], 2) == 0.03 and not by_key["citation_validity"]["regressed"]
    assert by_key["route_accuracy"]["regressed"], "a 10-point routing drop must be flagged"
    assert by_key["latency_s"]["delta"] == 15.0 and not by_key["latency_s"]["regressed"], "slower is a cost, not a quality regression"
    assert regressions == ["Routing accuracy: 0.90 → 0.80"]


def test_tolerance_and_missing_metrics():
    _, regressions = compare.compare(A, B, tolerance=0.2)
    assert regressions == []
    rows, _ = compare.compare(A, run("x", "m", {}))
    assert all(r["delta"] is None for r in rows)


def test_cli_exit_code_and_table(tmp_path, capsys):
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(A)), b.write_text(json.dumps(B))
    assert compare.main([str(a), str(b)]) == 1
    out = capsys.readouterr()
    assert "| Routing accuracy | 90% | 80% | -10 pts ⚠ regression |" in out.out
    assert "REGRESSIONS" in out.err
    assert compare.main([str(a), str(a)]) == 0
