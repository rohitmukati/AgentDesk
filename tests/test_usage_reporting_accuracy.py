from types import SimpleNamespace

from app.llm.usage import (
    UsageSession,
    UsageTracker,
    _reported_usage,
    begin_usage_session,
    end_usage_session,
    log_session_summary,
    usage_step,
)


def _generation(usage_metadata=None, response_metadata=None, additional_kwargs=None):
    message = SimpleNamespace(
        usage_metadata=usage_metadata or {},
        response_metadata=response_metadata or {},
        additional_kwargs=additional_kwargs or {},
    )
    return SimpleNamespace(message=message, generation_info={})


def test_usage_parser_handles_flat_chat_result_and_nested_llm_result():
    metadata = {
        "input_tokens": 100,
        "output_tokens": 25,
        "total_tokens": 125,
        "output_token_details": {"reasoning": 7},
    }
    generation = _generation(metadata)

    flat = SimpleNamespace(generations=[generation], llm_output={})
    nested = SimpleNamespace(generations=[[generation]], llm_output={})

    expected = {
        "input_tokens": 100, "output_tokens": 25, "reasoning_tokens": 7,
        "reasoning_tokens_source": "provider", "total_tokens": 125,
    }
    assert _reported_usage(flat) == expected
    assert _reported_usage(nested) == expected


def test_explicit_zero_reasoning_is_not_conflated_with_missing_reasoning():
    explicit_zero = SimpleNamespace(
        generations=[_generation({
            "input_tokens": 10,
            "output_tokens": 4,
            "output_token_details": {"reasoning": 0},
        })],
        llm_output={},
    )
    missing = SimpleNamespace(
        generations=[_generation({"input_tokens": 10, "output_tokens": 4})],
        llm_output={},
    )

    assert _reported_usage(explicit_zero)["reasoning_tokens"] == 0
    assert _reported_usage(missing)["reasoning_tokens"] is None


def test_callback_records_the_call_under_the_active_step():
    session = UsageSession()
    token = begin_usage_session(session)
    try:
        tracker = UsageTracker("gemini/test-model")
        response = SimpleNamespace(
            generations=[[_generation({
                "input_tokens": 12,
                "output_tokens": 8,
                "output_token_details": {"reasoning": 3},
            })]],
            llm_output={},
        )
        with usage_step("router"):
            tracker.on_chat_model_start({}, [], run_id="callback-run")
            tracker.on_llm_end(response, run_id="callback-run")
    finally:
        end_usage_session(token)

    report = session.report(total_elapsed_ms=100)
    assert report["total_calls"] == 1
    assert report["calls"][0]["step"] == "router"
    assert report["calls"][0]["input_tokens"] == 12
    assert report["calls"][0]["reasoning_tokens"] == 3


def test_report_totals_distinguish_missing_fields_from_zero_and_track_call_time():
    session = UsageSession()
    session.record_call({
        "sequence": 1,
        "step": "router",
        "model": "gemini/test",
        "input_tokens": 100,
        "output_tokens": 25,
        "reasoning_tokens": 0,
        "duration_ms": 1200,
        "fallback": False,
        "status": "success",
    })
    session.record_call({
        "sequence": 2,
        "step": "gap analyst",
        "model": "gemini/test",
        "input_tokens": 50,
        "output_tokens": 10,
        "reasoning_tokens": None,
        "duration_ms": 800,
        "fallback": False,
        "status": "success",
    })

    report = session.report(total_elapsed_ms=5000)

    assert report["total_calls"] == 2
    assert report["input_tokens"] == 150
    assert report["output_tokens"] == 35
    assert report["total_tokens"] == 185  # reasoning tokens are already included in output
    assert report["input_tokens_complete"] is True
    assert report["output_tokens_complete"] is True
    assert report["tokens_complete"] is True
    assert report["reasoning_tokens"] == 0
    assert report["reasoning_tokens_complete"] is False
    assert report["llm_elapsed_ms"] == 2000
    assert report["total_elapsed_ms"] == 5000


def test_missing_input_count_marks_only_that_metric_partial():
    session = UsageSession()
    session.record_call({
        "sequence": 1,
        "step": "writer",
        "model": "gemini/test",
        "input_tokens": None,
        "output_tokens": 20,
        "reasoning_tokens": None,
        "duration_ms": 1,
        "fallback": False,
        "status": "success",
    })

    report = session.report(total_elapsed_ms=10)
    assert report["input_tokens_complete"] is False
    assert report["output_tokens_complete"] is True
    assert report["tokens_complete"] is False
    assert report["input_tokens"] == 0  # displayed as known partial, never as complete
    assert report["output_tokens"] == 20


def test_session_checkpoint_excludes_previous_calls_from_scoped_summary():
    session = UsageSession()
    session.record_call({"sequence": 1, "input_tokens": 1, "output_tokens": 1, "reasoning_tokens": 0, "duration_ms": 10})
    checkpoint = session.checkpoint()
    session.record_call({"sequence": 2, "input_tokens": 2, "output_tokens": 2, "reasoning_tokens": 1, "duration_ms": 20})

    later_calls = session.calls_since(checkpoint)
    assert len(later_calls) == 1
    assert later_calls[0]["sequence"] == 2
    scoped = log_session_summary("Research subgraph", session, checkpoint)
    assert scoped["total_calls"] == 1
    assert scoped["input_tokens"] == 2
    assert scoped["output_tokens"] == 2


def test_report_prefers_provider_total_and_derives_only_when_total_is_missing():
    session = UsageSession()
    session.record_call({
        "sequence": 1, "step": "planner", "model": "gemini/test",
        "input_tokens": 100, "output_tokens": 25, "reasoning_tokens": 7,
        "total_tokens": 130, "duration_ms": 10, "fallback": False, "status": "success",
    })
    session.record_call({
        "sequence": 2, "step": "writer", "model": "other/test",
        "input_tokens": 40, "output_tokens": 12, "reasoning_tokens": None,
        "total_tokens": None, "duration_ms": 20, "fallback": False, "status": "success",
    })

    report = session.report(total_elapsed_ms=100)
    assert report["total_tokens"] == 182  # 130 provider total + derived 40 input + 12 output
    assert report["total_tokens_complete"] is True
    assert report["total_tokens_reported_calls"] == 1

def test_total_tokens_are_partial_when_a_call_has_no_total_or_complete_parts():
    session = UsageSession()
    session.record_call({
        "sequence": 1, "step": "router", "model": "gemini/test",
        "input_tokens": 50, "output_tokens": 10, "total_tokens": 60,
        "reasoning_tokens": None, "duration_ms": 10, "fallback": False, "status": "success",
    })
    session.record_call({
        "sequence": 2, "step": "writer", "model": "unknown/test",
        "input_tokens": None, "output_tokens": 10, "total_tokens": None,
        "reasoning_tokens": None, "duration_ms": 10, "fallback": False, "status": "success",
    })

    report = session.report(total_elapsed_ms=100)
    assert report["total_tokens"] == 60
    assert report["total_tokens_complete"] is False
    assert report["total_tokens_known_calls"] == 1


def test_gemini_reasoning_is_derived_only_when_provider_total_reconciles():
    response = SimpleNamespace(
        generations=[_generation({"input_tokens": 145, "output_tokens": 39, "total_tokens": 184})],
        llm_output={},
    )
    gemini_usage = _reported_usage(response, "gemini/gemini-3.5-flash-lite")
    assert gemini_usage["reasoning_tokens"] == 0
    assert gemini_usage["reasoning_tokens_source"] == "derived_from_total"

    non_gemini_usage = _reported_usage(response, "other/provider-model")
    assert non_gemini_usage["reasoning_tokens"] is None
    assert non_gemini_usage["reasoning_tokens_source"] == "missing"

    inconsistent_response = SimpleNamespace(
        generations=[_generation({"input_tokens": 145, "output_tokens": 39, "total_tokens": 183})],
        llm_output={},
    )
    inconsistent_usage = _reported_usage(inconsistent_response, "gemini/gemini-3.5-flash-lite")
    assert inconsistent_usage["reasoning_tokens"] is None
    assert inconsistent_usage["reasoning_tokens_source"] == "missing"

    hidden_thoughts_response = SimpleNamespace(
        generations=[_generation({"input_tokens": 10, "output_tokens": 4, "total_tokens": 15})],
        llm_output={},
    )
    recovered_usage = _reported_usage(hidden_thoughts_response, "gemini/gemini-3.5-flash-lite")
    assert recovered_usage["reasoning_tokens"] == 1
    assert recovered_usage["output_tokens"] == 5
    assert recovered_usage["total_tokens"] == 15
    assert recovered_usage["reasoning_tokens_source"] == "derived_from_total"
