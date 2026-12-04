from app.agents.research.deep.engine import EvidenceCollector, build_tools
from app.agents.research.deep.validator import MAX_QUESTIONS, validate_plan


def test_cleans_dedupes_and_bounds():
    qs = ["  What is  alpha?  ", "what is alpha?", "ok", "", "How does beta work?"] + [f"distinct question number {i} here" for i in range(9)]
    check = validate_plan(qs, ["A", "a", "B", ""])
    assert check.ok and len(check.questions) == MAX_QUESTIONS
    assert check.questions[0] == "What is alpha?" and check.questions[1] == "How does beta work?"
    assert check.outline == ["A", "B"] and check.notes


def test_bad_input_is_not_ok():
    assert not validate_plan(None).ok and not validate_plan("text").ok and not validate_plan(["a", " "]).ok


def test_long_question_is_shortened():
    check = validate_plan(["word " * 200])
    assert check.ok and len(check.questions[0]) <= 300


def test_tool_rejects_then_falls_back_to_the_task():
    collector = EvidenceCollector({"research_task": "Compare X and Y in depth"})
    _, record_plan, _ = build_tools(collector, None)
    assert "rejected" in record_plan.invoke({"questions": [], "report_outline": []}).lower()
    assert collector.questions == []
    assert "single research" in record_plan.invoke({"questions": ["x"], "report_outline": []})
    assert collector.questions == ["Compare X and Y in depth"]
