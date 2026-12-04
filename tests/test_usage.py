from types import SimpleNamespace

from app.llm.usage import _reported_usage


def _result(message=None, llm_output=None):
    generations = [[SimpleNamespace(message=message)]] if message is not None else []
    return SimpleNamespace(generations=generations, llm_output=llm_output or {})


def test_reads_normalized_usage_metadata():
    message = SimpleNamespace(
        usage_metadata={
            "input_tokens": 123,
            "output_tokens": 45,
            "output_token_details": {"reasoning": 7},
        },
        response_metadata={},
        additional_kwargs={},
    )

    assert _reported_usage(_result(message)) == {
        "input_tokens": 123,
        "output_tokens": 45,
        "reasoning_tokens": 7,
        "reasoning_tokens_source": "provider",
        "total_tokens": None,
    }


def test_reads_raw_gemini_usage_metadata_from_response_metadata():
    message = SimpleNamespace(
        usage_metadata=None,
        response_metadata={
            "usage_metadata": {
                "prompt_token_count": 501,
                "candidates_token_count": 82,
                "thoughts_token_count": 19,
            }
        },
        additional_kwargs={},
    )

    assert _reported_usage(_result(message)) == {
        "input_tokens": 501,
        "output_tokens": 82,
        "reasoning_tokens": 19,
        "reasoning_tokens_source": "provider",
        "total_tokens": None,
    }


def test_reads_llm_output_usage_and_reasoning_details():
    response = _result(
        llm_output={
            "token_usage": {
                "prompt_tokens": 300,
                "completion_tokens": 60,
                "completion_tokens_details": {"reasoning_tokens": 12},
            }
        }
    )

    assert _reported_usage(response) == {
        "input_tokens": 300,
        "output_tokens": 60,
        "reasoning_tokens": 12,
        "reasoning_tokens_source": "provider",
        "total_tokens": None,
    }


def test_missing_provider_fields_remain_unreported():
    message = SimpleNamespace(usage_metadata=None, response_metadata={}, additional_kwargs={})

    assert _reported_usage(_result(message)) == {
        "input_tokens": None,
        "output_tokens": None,
        "reasoning_tokens": None,
        "reasoning_tokens_source": "missing",
        "total_tokens": None,
    }


def test_model_labels_match_between_structured_and_writer_calls():
    from app.llm.fallback import FallbackChatModel

    class ChatGoogleGenerativeAI:  # name matters: label logic inspects the class name
        model = "gemini-3.5-flash-lite"

    class ChatGroq:
        model_name = "llama-3.3-70b-versatile"

    assert FallbackChatModel._model_label(ChatGoogleGenerativeAI()) == "gemini-3.5-flash-lite"
    assert FallbackChatModel._model_label(ChatGroq()) == "groq/llama-3.3-70b-versatile"
