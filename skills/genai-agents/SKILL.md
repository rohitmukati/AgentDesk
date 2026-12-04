---
name: genai-agents
description: Build and test LLM multi-agent systems (planner, researcher, writer, reviewer with LangGraph) so the logic is proven with a fake model and a real model can be plugged in.
---

# GenAI multi-agent projects

The sandbox has langgraph and langchain-core but NO internet, so it can never call a real model. This changes how you work:
build the agents around a plain function `llm(prompt) -> str`, test the whole flow with a scripted `FakeLLM`, and give the
user the few lines that plug in a real model on their own machine. Never pretend a real model was called.

## Steps
1. Name the agents and what each one does (for example planner, researcher, writer, reviewer) and draw the flow in one line:
   `planner -> researcher -> writer -> reviewer -> (back to writer | end)`.
2. State is a `TypedDict`; every node is a small function that returns only the keys it changes. Keep one job per node.
3. Every loop needs a hard limit (a round counter), so the graph always ends even if the model never approves.
4. The model is passed in (`build_graph(llm)`), never created inside a node. Tools, if any, are plain functions passed in the
   same way.
5. Create the files with `workspace_create_file` (`agents/__init__.py` empty, `agents/graph.py`, `tests/test_graph.py`,
   `requirements.txt`, `README.md`). Write tests with a scripted `FakeLLM` that cover: the straight path, the review loop, and
   that the round limit stops the loop.
6. Run `python -m pytest -q -p no:cacheprovider` with `sandbox_run_bash` and show the real result.
7. In the README and in your answer, give the real-model lines (below) and say clearly that they were NOT run here. Put keys in
   environment variables (`GOOGLE_API_KEY`), never in the code. `requirements.txt`: langgraph, langchain-core, and the
   provider package (for example langchain-google-genai).
8. Offer the project as a download: `python -m zipfile -c multiagent.zip multiagent/`.

## Rules
- Do not describe agent "behaviour" you have not seen in a test run. Quality of real answers depends on the real model and
  prompts, and can only be judged by the user with a real key.
- Prefer a fixed graph (known edges) over letting a model decide the next step, unless the user asks for a supervisor agent;
  if you add one, validate its choice against the list of allowed node names.
- Prompts are strings in one place (top of the file) so the user can edit them.

## Example: planner -> researcher -> writer -> reviewer with a review loop (run and tested)
```python
# agents/graph.py
from typing import Callable, TypedDict

from langgraph.graph import END, START, StateGraph

LLM = Callable[[str], str]          # any function: prompt text in, answer text out


class State(TypedDict, total=False):
    question: str
    plan: str
    notes: str
    draft: str
    review: str
    rounds: int


def build_graph(llm: LLM, max_rounds: int = 2):
    """planner -> researcher -> writer -> reviewer; the reviewer may send the draft back to the writer."""

    def planner(state: State) -> State:
        return {"plan": llm(f"Make a 3-step plan to answer: {state['question']}")}

    def researcher(state: State) -> State:
        return {"notes": llm(f"Question: {state['question']}\nPlan: {state['plan']}\nWrite short research notes.")}

    def writer(state: State) -> State:
        feedback = state.get("review", "")
        return {"draft": llm(f"Notes: {state['notes']}\nReviewer feedback: {feedback}\nWrite the final answer."),
                "rounds": state.get("rounds", 0) + 1}

    def reviewer(state: State) -> State:
        return {"review": llm(f"Review this answer. Reply APPROVED or give feedback: {state['draft']}")}

    def after_review(state: State) -> str:
        approved = state["review"].strip().upper().startswith("APPROVED")
        return END if approved or state["rounds"] >= max_rounds else "writer"   # a hard round limit: loops must always end

    graph = StateGraph(State)
    for name, node in [("planner", planner), ("researcher", researcher), ("writer", writer), ("reviewer", reviewer)]:
        graph.add_node(name, node)
    graph.add_edge(START, "planner")
    graph.add_edge("planner", "researcher")
    graph.add_edge("researcher", "writer")
    graph.add_edge("writer", "reviewer")
    graph.add_conditional_edges("reviewer", after_review, {"writer": "writer", END: END})
    return graph.compile()
```

```python
# tests/test_graph.py
from agents.graph import build_graph


class FakeLLM:
    """No internet in the sandbox, so tests use a scripted model. Real code passes a real model instead."""
    def __init__(self, review_answers):
        self.review_answers, self.calls = list(review_answers), []

    def __call__(self, prompt: str) -> str:
        self.calls.append(prompt)
        if prompt.startswith("Review"):
            return self.review_answers.pop(0)
        return "ok: " + prompt.split(":")[0]


def test_approved_first_time():
    llm = FakeLLM(["APPROVED"])
    result = build_graph(llm).invoke({"question": "What is RAG?"})
    assert result["rounds"] == 1 and result["draft"].startswith("ok:")
    assert len(llm.calls) == 4          # planner, researcher, writer, reviewer


def test_reviewer_sends_it_back_once_then_stops_at_the_round_limit():
    llm = FakeLLM(["Too short", "Still too short"])
    result = build_graph(llm, max_rounds=2).invoke({"question": "What is RAG?"})
    assert result["rounds"] == 2        # never loops forever
```

Plug in a real model on the user's own machine (not run in the sandbox):
```python
from langchain_google_genai import ChatGoogleGenerativeAI
from agents.graph import build_graph

model = ChatGoogleGenerativeAI(model="gemini-2.5-flash")          # reads GOOGLE_API_KEY from the environment
graph = build_graph(lambda prompt: model.invoke(prompt).content)
print(graph.invoke({"question": "What is RAG?"})["draft"])
```
Run: `python -m pytest -q -p no:cacheprovider` (expected: `2 passed`).
