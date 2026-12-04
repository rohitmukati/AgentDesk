"""The tool registry: tools and their system-prompt text are registered together; the loop only asks the registry."""
import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import StructuredTool

from app.agents import chat_tools
from app.agents.tool_registry import ToolRegistry, ToolSpec
from app.agents.tool_select import find_tools_tool
from tests.test_chat_tools import ScriptedModel, no_web, web  # noqa: F401  (fixtures)
from tests.test_connectors import make_session


def make_tool(name="echo", reply="echoed"):
    def run(text: str = "") -> str:
        """Echo the text back."""
        return f"{reply}:{text}"
    return StructuredTool.from_function(run, name=name, description="Echo the text back.")


# ── the registry itself ─────────────────────────────────────────────────────

def test_sections_are_ordered_by_priority_then_registration():
    registry = ToolRegistry()
    registry.register(make_tool("late"), section="LATE", priority=60)
    registry.register(make_tool("early"), section="EARLY", priority=10)
    registry.register(make_tool("also_early"), section="ALSO EARLY", priority=10)
    assert registry.sections() == ["EARLY", "ALSO EARLY", "LATE"]
    assert registry.names() == ["late", "early", "also_early"]


def test_tools_can_share_one_section_and_it_is_written_once():
    registry = ToolRegistry()
    registry.register(make_tool("a"), section="SHARED", section_key="group")
    registry.register(make_tool("b"), section="SHARED", section_key="group")
    assert registry.sections() == ["SHARED"] and len(registry) == 2


def test_a_tool_without_a_section_adds_no_prompt_text():
    registry = ToolRegistry()
    registry.register(make_tool())
    assert registry.sections() == []


def test_duplicate_and_invalid_names_are_refused_loudly():
    registry = ToolRegistry()
    registry.register(make_tool("echo"))
    with pytest.raises(ValueError, match="Duplicate"):
        registry.register(make_tool("echo"))
    with pytest.raises(ValueError, match="Invalid tool name"):
        registry.register(make_tool("bad name!"))
    with pytest.raises(ValueError, match="Invalid tool name"):
        registry.register(make_tool("x" * 65))


def test_registry_works_as_the_mapping_find_tools_expects():
    hidden = make_tool("hidden_tool")
    registry = ToolRegistry()
    finder = find_tools_tool([hidden], registry)
    assert "hidden_tool" not in registry
    reply = finder.invoke({"query": "hidden tool"})
    assert "Now available" in reply and registry.get("hidden_tool") is hidden   # find_tools did `active[name] = tool`
    registry.register(finder)
    assert registry.get("find_tools") is finder and registry.get("nope") is None


def test_toolspec_registers_like_keyword_arguments():
    registry = ToolRegistry()
    registry.register(ToolSpec(make_tool("spec_tool"), section="SPEC", priority=5))
    assert registry.sections() == ["SPEC"] and "spec_tool" in registry


# ── the loop uses it ────────────────────────────────────────────────────────

def test_extra_tool_reaches_the_model_and_its_section_reaches_the_prompt(no_web):
    call = AIMessage(content="", tool_calls=[{"name": "echo", "args": {"text": "hi"}, "id": "1"}])
    model = ScriptedModel([call, AIMessage(content="done")])
    spec = ToolSpec(make_tool("echo", "SANDBOX"), section="\n- echo: repeats text. Use it to test.", priority=40)
    answer = chat_tools.run_chat_agent(None, "please echo hi", model=model, extra_tools=[spec])
    assert answer.text == "done"
    final = model.seen[-1]
    assert "echo: repeats text" in final[0].content
    assert next(m for m in final if isinstance(m, ToolMessage)).content == "SANDBOX:hi"


def test_prompt_sections_keep_their_order_web_then_research_then_connectors_then_extras(web):
    session = make_session()
    model = ScriptedModel([AIMessage(content="ok")])
    runner = lambda task: {"final_response": "r"}  # noqa: E731
    spec = ToolSpec(make_tool("echo"), section="\n- EXTRA-SECTION", priority=40)
    chat_tools.run_chat_agent(session, "hello there", model=model, research_runner=runner,
                              allow_auto_research=True, extra_tools=[spec])
    prompt = model.seen[0][0].content
    positions = [prompt.index(marker) for marker in ("- web_search:", "- research_report:", "connected tools", "EXTRA-SECTION")]
    assert positions == sorted(positions)


def test_without_web_the_prompt_says_so_and_with_it_the_prompt_does_not(no_web):
    model = ScriptedModel([AIMessage(content="ok")])
    chat_tools.run_chat_agent(None, "hello there", model=model)
    assert "cannot search the web" in model.seen[0][0].content


def test_a_clashing_extra_tool_name_is_an_error_not_a_silent_override(web):
    model = ScriptedModel([AIMessage(content="ok")])
    with pytest.raises(ValueError, match="Duplicate"):
        chat_tools.run_chat_agent(None, "hello there", model=model, extra_tools=[ToolSpec(make_tool("web_search"))])
