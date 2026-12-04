"""The agent loop's own model call (run_chat_agent) gets the same last chance as the plain fallback model:
when Gemini AND the Groq backup both refuse because of a per-minute rate limit, wait once and try Gemini again.

Before this, only the plain model wrapper waited; a tool run (many calls in a few seconds) failed straight away with
"rate-limiting requests right now". Daily quotas, partial answers and a second refusal still fail, as before.
"""
import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.agents import chat_tools
from tests.test_chat_tools import ScriptedModel, no_web  # noqa: F401 - fixture
from tests.test_chat_upgrades import Boom

RATE = "429 RESOURCE_EXHAUSTED: rate limit exceeded for gemini-flash-lite per minute"
GROQ_TOO_BIG = "Fallback skipped: request too large for the backup model (about 65000 tokens, limit about 5000)."


class Primary:
    """Fails `fail_times` times with `error`, then answers."""

    def __init__(self, error, fail_times=2, answer="Answered after the wait."):
        self.error, self.fail_times, self.answer, self.calls, self.seen = error, fail_times, answer, 0, []

    def bind_tools(self, tools):
        return self

    def stream(self, messages):
        self.calls += 1
        self.seen.append(list(messages))
        if self.calls <= self.fail_times:
            raise RuntimeError(self.error)
        yield AIMessage(content=self.answer)


@pytest.fixture
def sleeps(monkeypatch):
    waited = []
    monkeypatch.setattr(chat_tools.time, "sleep", lambda seconds: waited.append(seconds))
    return waited


def run(primary, backup, **kwargs):
    return chat_tools.run_chat_agent(None, "hi there", model=primary, fallback_model=backup, **kwargs)


def test_both_providers_rate_limited_waits_once_and_the_main_model_answers(no_web, sleeps):
    primary = Primary(RATE, fail_times=1)           # the first try fails (no retry hint: straight to the backup, which refuses too)
    answer = run(primary, Boom(RuntimeError(GROQ_TOO_BIG)))
    assert answer.text == "Answered after the wait."
    assert sleeps == [30] and primary.calls == 2


def test_the_wait_follows_the_hint_in_the_error(no_web, sleeps):
    primary = Primary("429 quota exceeded. Please retry in 40s", fail_times=1)   # 40 s is too long for the short retry, fine for the last chance
    run(primary, Boom(RuntimeError(GROQ_TOO_BIG)))
    assert sleeps == [41]


def test_the_last_try_keeps_the_original_messages_with_their_images(no_web, sleeps):
    primary = Primary(RATE, fail_times=1)
    run(primary, Boom(RuntimeError(GROQ_TOO_BIG)))
    assert primary.seen[-1] == primary.seen[0]


def test_a_daily_quota_is_never_waited_for(no_web, sleeps):
    primary = Primary("429 RESOURCE_EXHAUSTED: quota exceeded, limit per day (PerDay) retry in 21h", fail_times=9)
    with pytest.raises(RuntimeError, match="backup model also failed"):
        run(primary, Boom(RuntimeError(GROQ_TOO_BIG)))
    assert sleeps == [] and primary.calls == 1


def test_a_long_retry_hint_is_not_waited_for(no_web, sleeps):
    primary = Primary("429 quota. retry in 3600s", fail_times=9)
    with pytest.raises(RuntimeError, match="backup model also failed"):
        run(primary, Boom(RuntimeError("groq 500")))
    assert sleeps == []


def test_the_wait_can_be_turned_off(no_web, sleeps, monkeypatch):
    from app.llm import fallback
    monkeypatch.setattr(fallback, "LAST_CHANCE_MAX_WAIT_SECONDS", 0)
    with pytest.raises(RuntimeError, match="backup model also failed"):
        run(Primary(RATE, fail_times=9), Boom(RuntimeError(GROQ_TOO_BIG)))
    assert sleeps == []


def test_a_second_refusal_after_the_wait_still_fails_clearly(no_web, sleeps):
    primary = Primary(RATE, fail_times=9)
    with pytest.raises(RuntimeError, match="backup model also failed"):
        run(primary, Boom(RuntimeError(GROQ_TOO_BIG)))
    assert len(sleeps) == 1 and primary.calls == 2        # the first try and the one last try; never a third


def test_text_already_shown_is_never_repeated_by_the_last_chance(no_web, sleeps):
    pieces = []
    backup = Boom(RuntimeError("429 rate limit"), partial="Half an answer")
    with pytest.raises(RuntimeError):
        run(Boom(RuntimeError(RATE)), backup, on_token=pieces.append)
    assert "".join(pieces) == "Half an answer" and sleeps == []


def test_a_backup_that_answers_still_wins_without_any_wait(no_web, sleeps):
    backup = ScriptedModel([AIMessage(content="Groq answered.")])
    assert run(Boom(RuntimeError(RATE)), backup).text == "Groq answered."
    assert sleeps == []


def test_the_user_sees_a_waiting_step_while_the_loop_waits(no_web, sleeps):
    events = []
    config = {"configurable": {"progress_callback": events.append}}
    primary = Primary(RATE, fail_times=1)
    chat_tools.run_chat_agent(None, "hi there", config, model=primary, fallback_model=Boom(RuntimeError(GROQ_TOO_BIG)))
    waiting = [event for event in events if event["id"] == "rate-limit-wait"]
    assert [event["status"] for event in waiting] == ["started", "completed"]
    assert "rate limit" in waiting[0]["title"].lower() and "seconds" in waiting[0]["detail"]
