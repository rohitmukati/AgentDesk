"""Promoting a production trace into the regression dataset (evals/promote.py). Offline: LangSmith is faked."""
import json
from types import SimpleNamespace

import pytest

from evals import dataset as ds
from evals import promote

RUN_ID = "7c1e5d2a-0000-4000-8000-000000000001"


def research_run(**overrides):
    base = dict(
        id=RUN_ID, name="research_agent.request", tags=["research-agent", "stream", "route:research"],
        inputs={"topic": "What changed in Python 3.14?", "conversation_context": "Earlier we compared runtimes.",
                "route": "research", "research_query": "Python 3.14 changes"},
    )
    return SimpleNamespace(**{**base, **overrides})


def chat_run(text):
    message = lambda kind, content: {"lc": 1, "type": "constructor", "id": ["langchain", "schema", "messages", kind],
                                     "kwargs": {"content": content, "type": kind.removesuffix("Message").lower().replace("human", "human")}}
    return SimpleNamespace(
        id=RUN_ID, name="research_agent.chat", tags=["research-agent", "route:chat"],
        inputs={"messages": [[message("SystemMessage", "You are helpful."), message("HumanMessage", text)]]},
    )


def test_research_run_becomes_an_example_with_its_actual_route():
    row = promote.build_example(research_run())
    assert row["inputs"] == {"query": "What changed in Python 3.14?", "conversation_context": "Earlier we compared runtimes."}
    assert row["reference"] == {"expected_route": "research"}
    assert row["category"] == "production" and row["key"].startswith("prod-what-changed-in-python-3-14-")


def test_chat_run_query_is_unwrapped_from_the_context_envelope():
    wrapped = ("Conversation memory and recent history (use only when relevant; the current user message takes priority):\n"
               "User: hi\n\nCurrent user message:\nWhat is 17 * 23?")
    row = promote.build_example(chat_run(wrapped))
    assert row["inputs"]["query"] == "What is 17 * 23?"
    assert row["inputs"]["conversation_context"].endswith("User: hi")
    assert row["reference"]["expected_route"] == "chat"


def test_plain_chat_message_without_context():
    assert promote.build_example(chat_run("Hello there"))["inputs"] == {"query": "Hello there"}


def test_explicit_route_notes_and_key_win():
    row = promote.build_example(research_run(), key="prod-py314", expected_route="research", notes="  Cite the changelog. ")
    assert row["key"] == "prod-py314" and row["reference"]["notes"] == "Cite the changelog."


def test_invalid_route_and_unusable_runs_are_rejected():
    with pytest.raises(ValueError):
        promote.build_example(research_run(), expected_route="banana")
    with pytest.raises(ValueError):
        promote.build_example(SimpleNamespace(id=RUN_ID, name="x", tags=[], inputs={"unrelated": 1}))


def test_append_keeps_the_dataset_valid(tmp_path):
    path = tmp_path / "data.jsonl"
    path.write_text(json.dumps({"key": "a", "category": "chat", "inputs": {"query": "Hi"}, "reference": {"expected_route": "chat"}}))
    row = promote.build_example(research_run(), key="prod-1")
    promote.append_example(path, row)
    assert [e["key"] for e in ds.load_examples(path)] == ["a", "prod-1"]


def test_duplicate_key_is_refused_and_file_is_restored(tmp_path):
    path = tmp_path / "data.jsonl"
    row = promote.build_example(research_run(), key="prod-1")
    promote.append_example(path, row)
    before = path.read_text()
    with pytest.raises(ValueError, match="duplicate"):
        promote.append_example(path, row)
    assert path.read_text() == before


class FakeClient:
    def __init__(self, run):
        self.run, self.filters = run, []

    def read_run(self, run_id):
        assert run_id == RUN_ID
        return self.run

    def list_runs(self, **kwargs):
        self.filters.append(kwargs)
        return [self.run]


def test_cli_dry_run_prints_without_writing(tmp_path, capsys):
    data = tmp_path / "d.jsonl"
    data.write_text("")
    assert promote.main([RUN_ID, "--data", str(data), "--dry-run"], client=FakeClient(research_run())) == 0
    assert json.loads(capsys.readouterr().out)["inputs"]["query"] == "What changed in Python 3.14?"
    assert data.read_text() == ""


def test_cli_appends_and_lists_downvoted_runs(tmp_path, capsys):
    data = tmp_path / "d.jsonl"
    data.write_text("")
    client = FakeClient(research_run())
    assert promote.main([RUN_ID, "--data", str(data), "--key", "prod-x"], client=client) == 0
    assert ds.load_examples(data)[0]["key"] == "prod-x"
    assert promote.main(["--list-downvoted"], client=client) == 0
    assert RUN_ID in capsys.readouterr().out
    assert client.filters[0]["is_root"] is True and "user_score" in client.filters[0]["filter"]


def test_cli_requires_a_run_id_or_list_flag():
    assert promote.main([], client=FakeClient(research_run())) == 2
