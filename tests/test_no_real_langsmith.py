"""The suite must never talk to the real LangSmith service, whatever the developer's environment says."""
import os


def test_endpoint_is_forced_to_a_closed_local_port():
    # conftest assigns this before every test; a developer's real LANGSMITH_ENDPOINT must not survive it.
    assert os.environ["LANGSMITH_ENDPOINT"] == "http://127.0.0.1:9"
