"""Ground-truth correctness metric, dataset validation for it, and the judge-independence safeguards."""
import json

import pytest

from evals import checks, dataset, evaluators, judge
from evals.report import aggregate, render_markdown


# ── answer_correctness ───────────────────────────────────────────────────────

def test_correct_only_when_every_group_is_present():
    text = "Git was created by Linus Torvalds and first released in 2005."
    assert checks.answer_correctness(text, ["Torvalds", "2005"])["correct"]
    partial = checks.answer_correctness("Git was created by Linus Torvalds.", ["Torvalds", "2005"])
    assert not partial["correct"] and partial["missing"] == ["2005"]


def test_alternatives_inside_a_group_and_case_insensitivity():
    assert checks.answer_correctness("Entered into force on August 1, 2024.", ["1 august 2024|august 1, 2024"])["correct"]


def test_a_known_wrong_answer_fails_even_if_the_right_one_is_also_mentioned():
    verdict = checks.answer_correctness("It was 2004, or maybe 2005.", ["2005"], wrong=["2004"])
    assert not verdict["correct"] and verdict["wrong"] == ["2004"]


def test_no_ground_truth_is_never_reported_correct():
    assert not checks.answer_correctness("anything", [])["correct"]


def _scores(outputs, reference):
    return {r["key"]: r["score"] for r in evaluators.deterministic_scores(outputs, reference)}


def test_evaluator_emits_answer_correctness_and_ignores_the_sources_list():
    reference = {"expected_route": "any", "ground_truth": ["Torvalds", "2005"], "wrong_answers": ["Stallman"]}
    good = {"route": "chat", "final_response": "Linus Torvalds, 2005.", "error": None}
    assert _scores(good, reference)["answer_correctness"] == 1.0
    # a wrong-answer string that only appears in a source title must not count against the answer
    research = {"route": "research", "error": None, "evidence": [{"url": "https://a.org", "title": "Stallman", "content": "x"}],
                "final_response": "Linus Torvalds, 2005 [Source 1].\n\n## Sources\n- [Source 1] Stallman (https://a.org)"}
    assert _scores(research, reference)["answer_correctness"] == 1.0
    bad = {"route": "chat", "final_response": "Richard Stallman, 1985.", "error": None}
    assert _scores(bad, reference)["answer_correctness"] == 0.0


def test_evaluator_is_not_applicable_without_ground_truth():
    out = {"route": "chat", "final_response": "Hello", "error": None}
    assert _scores(out, {"expected_route": "any"})["answer_correctness"] is None


def test_metric_appears_in_the_report():
    rows = [{"key": k, "category": "groundtruth", "scores": {"answer_correctness": v}, "outputs": {}, "reference": {}}
            for k, v in (("a", 1.0), ("b", 0.0))]
    md = render_markdown(aggregate(rows), {"variant": "t"})
    assert "Answer correctness (ground truth)" in md and "50%" in md


# ── dataset ──────────────────────────────────────────────────────────────────

def _write(tmp_path, reference):
    path = tmp_path / "d.jsonl"
    path.write_text(json.dumps({"key": "k", "category": "c", "inputs": {"query": "q"}, "reference": reference}) + "\n")
    return path


@pytest.mark.parametrize("bad", ["Torvalds", [], [""], [1]])
def test_malformed_ground_truth_is_rejected(tmp_path, bad):
    with pytest.raises(ValueError, match="ground_truth"):
        dataset.load_examples(_write(tmp_path, {"expected_route": "any", "ground_truth": bad}))


def test_shipped_dataset_has_ground_truth_examples_that_are_well_formed():
    examples = dataset.load_examples()
    gt = [e for e in examples if e["category"] == "groundtruth"]
    assert len(gt) >= 25
    answerable = [e for e in gt if e["reference"].get("ground_truth")]
    assert len(answerable) >= 25
    assert all(e["reference"].get("expects_abstention") for e in gt if not e["reference"].get("ground_truth"))


# ── judge independence ───────────────────────────────────────────────────────

def test_self_judging_is_detected(monkeypatch):
    monkeypatch.delenv("EVAL_JUDGE_PROVIDER", raising=False)
    monkeypatch.setenv("EVAL_JUDGE_MODEL", "gemini-x")
    assert judge.is_self_judging({"gemini-x", None})
    assert not judge.is_self_judging({"gemini-y"})
    monkeypatch.setenv("EVAL_JUDGE_PROVIDER", "groq")
    assert not judge.is_self_judging({"gemini-x"})


def test_report_warns_when_the_judge_is_the_writer():
    md = render_markdown(aggregate([]), {"variant": "t", "judge": "gemini/x", "judge_self": True})
    assert "same model that wrote the answers" in md
    assert "same model that wrote the answers" not in render_markdown(aggregate([]), {"variant": "t", "judge": "groq/y"})


def test_evidence_budget_for_the_judge_can_be_lowered(monkeypatch):
    evidence = [{"title": f"T{i}", "url": f"https://a.org/{i}", "content": "x" * 3000} for i in range(10)]
    monkeypatch.delenv("EVAL_JUDGE_MAX_EVIDENCE_CHARS", raising=False)
    assert "omitted" not in judge.format_evidence(evidence)
    monkeypatch.setenv("EVAL_JUDGE_MAX_EVIDENCE_CHARS", "7000")
    assert "omitted" in judge.format_evidence(evidence)
    monkeypatch.setenv("EVAL_JUDGE_MAX_EVIDENCE_CHARS", "junk")
    assert judge.max_evidence_chars() == judge.MAX_TOTAL_EVIDENCE_CHARS
