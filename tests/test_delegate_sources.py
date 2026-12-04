"""delegate: the helper must give every figure with its source, and the lead must not present unsourced figures as fact."""
from app.agents import delegate_tools as dt


def test_helper_brief_demands_a_source_for_every_figure():
    brief = dt.HELPER_BRIEF.format(words=dt.REPORT_WORDS, task="Research X")
    assert "square brackets" in brief and "[tiobe.com]" in brief
    assert "not found" in brief and "(unverified)" in brief
    assert "from memory" in brief and brief.rstrip().endswith("Research X")


def test_lead_agent_is_told_to_use_only_sourced_figures_and_add_a_source_column(monkeypatch):
    monkeypatch.setenv("DELEGATE_ENABLED", "true")
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "true")
    section = dt.delegate_tool_specs("o", "c")[0].section
    assert "every number with its source" in section
    assert "(unverified)" in section and "Source" in section
    assert "at most 3 times" in section and "3 or more big independent parts" in section


def test_helper_brief_asks_for_primary_sources_and_marks_secondary_ones():
    brief = dt.HELPER_BRIEF.format(words=dt.REPORT_WORDS, task="Research X")
    assert "Primary sources first" in brief
    assert "tiobe.com" in brief and "survey.stackoverflow.co" in brief
    assert '"(secondary)"' in brief
    assert "do not mix a growth rate into a rank" in brief
    assert brief.count("\\") == 0   # no stray line-continuation backslashes in the prompt text


def test_lead_agent_gets_a_source_column_and_keeps_figures_in_their_own_row(monkeypatch):
    monkeypatch.setenv("DELEGATE_ENABLED", "true")
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "true")
    section = dt.delegate_tool_specs("o", "c")[0].section
    assert '"Source" column' in section and "(secondary)" in section
    assert "row of the metric" in section
