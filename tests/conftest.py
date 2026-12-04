import os

import pytest


@pytest.fixture(autouse=True)
def _reset_rate_limit_counters():
    """Rate-limit counters are process-wide; start every test with a clean slate."""
    from app.core import rate_limit

    rate_limit._counters.clear()
    yield
    rate_limit._counters.clear()


@pytest.fixture(autouse=True)
def _isolate_tracing_environment():
    """Code under test (configure_tracing, the eval runner) writes LANGSMITH_*/LANGCHAIN_* straight into os.environ.

    Without this, one test that switches tracing on would leave it on for every later test, and those would start
    uploading real traces at interpreter exit. Snapshot and restore around every test.
    """
    prefixes = ("LANGSMITH_", "LANGCHAIN_", "TRACE_HASH_")
    saved = {k: v for k, v in os.environ.items() if k.startswith(prefixes)}
    # Safety net: no test may reach the real LangSmith service, whatever key it sets. Port 9 refuses connections.
    # Assigned, not defaulted: a developer's own LANGSMITH_ENDPOINT (EU account, .env file) must not win in tests.
    os.environ["LANGSMITH_ENDPOINT"] = "http://127.0.0.1:9"
    yield
    for key in [k for k in os.environ if k.startswith(prefixes)]:
        del os.environ[key]
    os.environ.update(saved)
    try:  # a client cached by one test (with its endpoint and scrubbing hooks) must not serve the next
        import langsmith.run_trees as run_trees

        run_trees._CLIENT = None
    except Exception:  # langsmith not installed, or its internals moved: nothing to reset
        pass


@pytest.fixture(autouse=True)
def _no_real_project_store(monkeypatch):
    """Chats look up their project in every message; no test may reach a real Supabase for that. Tests of projects
    patch `get_project_store` themselves."""
    import app.services.project_context as project_context

    class NoProjects:
        def get_conversation_project_id(self, *args):
            return None

    monkeypatch.setattr(project_context, "get_project_store", lambda: NoProjects())
