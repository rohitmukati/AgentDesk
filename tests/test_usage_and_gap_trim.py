from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from app.llm import usage


def test_usage_tracker_counts_real_token_metadata():
    before = usage.snapshot()
    message = AIMessage(
        content="hello",
        usage_metadata={
            "input_tokens": 1200, "output_tokens": 300, "total_tokens": 1500,
            "output_token_details": {"reasoning": 100},
        },
    )
    model = GenericFakeChatModel(messages=iter([message]), callbacks=[usage.UsageTracker("fake-model")])
    model.invoke("hi")

    used = usage.log_run_summary("Test run", before)
    assert used == {"calls": 1, "input": 1200, "output": 300, "reasoning": 100}


def test_usage_tracker_counts_calls_without_usage_metadata():
    before = usage.snapshot()
    model = GenericFakeChatModel(messages=iter([AIMessage(content="x")]), callbacks=[usage.UsageTracker("fake")])
    model.invoke("hi")
    used = usage.log_run_summary("Test run", before)
    assert used["calls"] == 1 and used["input"] == 0
