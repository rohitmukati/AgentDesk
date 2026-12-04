"""When the primary model AND the backup both refuse because of a per-minute rate limit, the call waits once and tries the
primary again instead of failing the whole run. Daily quotas and plain overloads are not waited for."""
import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.llm import fallback as fb

RATE = "429 RESOURCE_EXHAUSTED. You exceeded your current quota, please retry later."
RATE_HINT = "429 RESOURCE_EXHAUSTED: Please retry in 9.9s."
DAILY = "429 RESOURCE_EXHAUSTED: Quota exceeded for metric GenerateRequestsPerDayPerProjectPerModel-FreeTier"
OVERLOAD = "503 UNAVAILABLE. The model is overloaded. Please try again later."


class Scripted(BaseChatModel):
    script: list = []
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _next(self) -> ChatResult:
        item = self.script[min(self.calls, len(self.script) - 1)]
        self.calls += 1
        if isinstance(item, Exception):
            raise item
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=item))])

    def _generate(self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
        return self._next()

    async def _agenerate(self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
        return self._next()


@pytest.fixture
def sleeps(monkeypatch):
    waited: list[float] = []

    async def fake_async_sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr(fb, "time", SimpleNamespace(sleep=waited.append, perf_counter=__import__("time").perf_counter))
    monkeypatch.setattr(fb, "asyncio", SimpleNamespace(sleep=fake_async_sleep))
    return waited


def model(primary, backup):
    return fb.FallbackChatModel(primary=Scripted(script=primary), fallback=Scripted(script=backup))


MESSAGES = [HumanMessage(content="hello")]


# ── the waiting rule itself ─────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text,expected", [
    (RATE, 30.0),                                   # a rate limit without a hint: assume per-minute
    ("429 rate limit. Please retry in 38s.", 39.0),  # the provider says how long
    ("429 rate limit. Please retry in 90s.", None),  # longer than we are willing to wait
    ("429 retry in 21h56m0.15s", None),              # a daily quota
    (DAILY, None),
    (OVERLOAD, None),                                # an overload already had its short retry
    ("ValueError: something else", None),
])
def test_last_chance_wait_rule(text, expected):
    assert fb._last_chance_wait(RuntimeError(text)) == expected


def test_last_chance_can_be_turned_off(monkeypatch):
    monkeypatch.setattr(fb, "LAST_CHANCE_MAX_WAIT_SECONDS", 0)
    assert fb._last_chance_wait(RuntimeError(RATE)) is None


# ── sync and async calls ────────────────────────────────────────────────────────────────────────────────────
def test_both_rate_limited_then_the_primary_succeeds_after_one_wait(sleeps):
    llm = model([RuntimeError(RATE), "from primary"], [RuntimeError(RATE)])
    assert llm.invoke(MESSAGES).content == "from primary"
    assert sleeps == [30.0] and llm.primary.calls == 2 and llm.fallback.calls == 1


def test_a_hint_in_the_error_is_used_and_the_quick_retry_still_comes_first(sleeps):
    llm = model([RuntimeError(RATE_HINT), RuntimeError(RATE_HINT), "ok"], [RuntimeError(RATE)])
    assert llm.invoke(MESSAGES).content == "ok"
    assert sleeps == [10.9, 10.9]       # quick retry, then the last chance


def test_if_the_last_try_fails_too_the_error_names_both_providers(sleeps):
    llm = model([RuntimeError(RATE)], [RuntimeError(RATE)])
    with pytest.raises(RuntimeError, match="fallback model also failed"):
        llm.invoke(MESSAGES)
    assert llm.primary.calls == 2 and sleeps == [30.0]     # exactly one extra try, never a loop


@pytest.mark.parametrize("text", [DAILY, OVERLOAD])
def test_daily_quota_and_plain_overload_do_not_wait(sleeps, text):
    llm = model([RuntimeError(text)], [RuntimeError(text)])
    with pytest.raises(RuntimeError, match="fallback model also failed"):
        llm.invoke(MESSAGES)
    assert 30.0 not in sleeps and llm.primary.calls <= 2


def test_when_the_backup_works_there_is_no_extra_wait(sleeps):
    llm = model([RuntimeError(RATE)], ["from backup"])
    assert llm.invoke(MESSAGES).content == "from backup" and sleeps == []


def test_async_call_waits_and_retries_the_primary(sleeps):
    llm = model([RuntimeError(RATE), "async ok"], [RuntimeError(RATE)])
    assert asyncio.run(llm.ainvoke(MESSAGES)).content == "async ok"
    assert sleeps == [30.0]


def test_streaming_waits_and_retries_the_primary(sleeps):
    llm = model([RuntimeError(RATE), "streamed"], [RuntimeError(RATE)])
    assert "".join(chunk.content for chunk in llm.stream(MESSAGES)) == "streamed"
    assert sleeps == [30.0]


def test_async_streaming_waits_and_retries_the_primary(sleeps):
    llm = model([RuntimeError(RATE), "streamed"], [RuntimeError(RATE)])

    async def collect():
        return "".join([chunk.content async for chunk in llm.astream(MESSAGES)])

    assert asyncio.run(collect()) == "streamed" and sleeps == [30.0]


def test_streaming_that_already_sent_text_is_never_retried(sleeps):
    class Half(Scripted):
        def _stream(self, messages, stop=None, run_manager=None, **kwargs):
            from langchain_core.messages import AIMessageChunk
            from langchain_core.outputs import ChatGenerationChunk
            yield ChatGenerationChunk(message=AIMessageChunk(content="part"))
            raise RuntimeError(RATE)

    llm = fb.FallbackChatModel(primary=Scripted(script=[RuntimeError(RATE)]), fallback=Half())
    got = []
    with pytest.raises(RuntimeError):
        for chunk in llm.stream(MESSAGES):
            got.append(chunk.content)
    assert got == ["part"] and sleeps == []


# ── structured output (planner / reviewer style calls) ──────────────────────────────────────────────────────
def test_structured_calls_get_the_same_last_chance(sleeps):
    class Struct:
        def __init__(self, script):
            self.script, self.calls = script, 0

        def invoke(self, *a, **k):
            item = self.script[min(self.calls, len(self.script) - 1)]
            self.calls += 1
            if isinstance(item, Exception):
                raise item
            return item

    primary, backup = Struct([RuntimeError(RATE), {"plan": "ok"}]), Struct([RuntimeError(RATE)])
    assert fb._ResilientStructured(primary, backup).invoke("x") == {"plan": "ok"}
    assert sleeps == [30.0]
