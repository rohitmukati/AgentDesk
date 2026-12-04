"""Production safeguards: unsafe switches are refused at startup AND ignored by the code that reads them."""
import pytest

from app.agents.research.deep import limits
from app.core import config, counters
from app.services import connector_guard
from app.services.connector_runtime import call_budget

GOOD_JWT = "x" * 40


@pytest.fixture
def prod(monkeypatch):
    for name in ("MCP_ALLOW_PRIVATE_HOSTS", "DEEP_REPORT_MODE", "WEB_CONCURRENCY", "REDIS_URL", "TRUST_PROXY_HEADERS",
                 "CORS_ORIGINS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("JWT_SECRET_KEY", GOOD_JWT)
    monkeypatch.setenv("API_KEY_ENCRYPTION_KEY", "k")
    monkeypatch.setattr(config, "ALLOW_SERVER_KEY_FALLBACK", False)
    return monkeypatch


def test_development_accepts_anything(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("MCP_ALLOW_PRIVATE_HOSTS", "true")
    assert config.validate_runtime_config() == []


def test_a_clean_production_config_starts(prod):
    assert config.validate_runtime_config() == []


@pytest.mark.parametrize("name,value", [
    ("MCP_ALLOW_PRIVATE_HOSTS", "true"),
])
def test_production_refuses_switches_that_turn_a_safety_control_off(prod, name, value):
    prod.setenv(name, value)
    with pytest.raises(config.ConfigError, match=name):
        config.validate_runtime_config()


def test_staging_is_as_strict_as_production(prod):
    prod.setenv("APP_ENV", "staging")
    prod.setenv("MCP_ALLOW_PRIVATE_HOSTS", "true")
    with pytest.raises(config.ConfigError):
        config.validate_runtime_config()


def test_a_typo_in_app_env_is_an_error_not_a_silent_development_mode(monkeypatch):
    monkeypatch.setenv("APP_ENV", "prodution")
    with pytest.raises(config.ConfigError, match="not recognised"):
        config.validate_runtime_config()
    monkeypatch.setenv("APP_ENV", "prod")  # a common alias is accepted
    assert config.app_env() == "production"


def test_production_needs_secrets(prod):
    prod.setenv("JWT_SECRET_KEY", "short")
    prod.setenv("API_KEY_ENCRYPTION_KEY", "")
    with pytest.raises(config.ConfigError) as exc:
        config.validate_runtime_config()
    assert "JWT_SECRET_KEY" in str(exc.value) and "API_KEY_ENCRYPTION_KEY" in str(exc.value)


def test_several_workers_need_redis_for_the_shared_limits(prod):
    prod.setenv("WEB_CONCURRENCY", "4")
    with pytest.raises(config.ConfigError, match="REDIS_URL"):
        config.validate_runtime_config()
    prod.setenv("REDIS_URL", "redis://localhost:6379/0")
    assert config.validate_runtime_config() == []


def test_explicit_server_key_fallback_in_production_is_allowed_but_warned(prod):
    prod.setattr(config, "ALLOW_SERVER_KEY_FALLBACK", True)
    assert any("ALLOW_SERVER_KEY_FALLBACK" in w for w in config.validate_runtime_config())


def test_server_key_fallback_defaults_follow_the_environment(monkeypatch):
    monkeypatch.delenv("ALLOW_SERVER_KEY_FALLBACK", raising=False)
    monkeypatch.setenv("APP_ENV", "production")
    assert config.env_bool("ALLOW_SERVER_KEY_FALLBACK", default=not config.is_production()) is False
    monkeypatch.setenv("APP_ENV", "development")
    assert config.env_bool("ALLOW_SERVER_KEY_FALLBACK", default=not config.is_production()) is True


def test_env_bool_never_turns_garbage_into_true():
    import os

    os.environ["X_FLAG"] = "maybe"
    try:
        assert config.env_bool("X_FLAG", False) is False and config.env_bool("X_FLAG", True) is True
    finally:
        del os.environ["X_FLAG"]


# ── defence in depth: the code ignores the unsafe switch even if startup validation never ran ──

def test_ssrf_guard_cannot_be_relaxed_in_production(monkeypatch):
    monkeypatch.setenv("MCP_ALLOW_PRIVATE_HOSTS", "true")
    monkeypatch.setenv("APP_ENV", "development")
    assert connector_guard.private_hosts_allowed() is True
    monkeypatch.setenv("APP_ENV", "production")
    assert connector_guard.private_hosts_allowed() is False
    with pytest.raises(connector_guard.UnsafeUrl):
        connector_guard.check_url("http://localhost:8080/mcp")


def test_report_mode_is_not_configurable_anywhere(monkeypatch):
    """No environment (not even development) can let the lead agent publish an unverified report."""
    monkeypatch.setenv("DEEP_REPORT_MODE", "autonomous")
    for env in ("development", "production"):
        monkeypatch.setenv("APP_ENV", env)
        assert not hasattr(limits, "report_mode") and not hasattr(limits, "hybrid_report")


def test_interactive_docs_are_hidden_in_production_and_staging():
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    code = "import app.main as m; print(m.app.docs_url, m.app.redoc_url, m.app.openapi_url)"
    base = {k: v for k, v in os.environ.items() if k not in {"APP_ENV", "JWT_SECRET_KEY", "API_KEY_ENCRYPTION_KEY"}}
    base["PYTHONPATH"] = str(root)

    def run(**env):
        return subprocess.run([sys.executable, "-c", code], cwd=root, env={**base, **env}, capture_output=True, text=True, timeout=120)

    dev = run()
    assert dev.returncode == 0, dev.stderr[-500:]
    assert dev.stdout.strip().splitlines()[-1] == "/docs /redoc /openapi.json"
    for env_name in ("production", "staging"):
        prod = run(APP_ENV=env_name, JWT_SECRET_KEY="x" * 40, API_KEY_ENCRYPTION_KEY="k")
        assert prod.returncode == 0, prod.stderr[-500:]
        assert prod.stdout.strip().splitlines()[-1] == "None None None"


def test_code_defaults_match_env_example():
    """A forgotten variable must not silently run a different model than the one the evals were run with."""
    from pathlib import Path

    example = {}
    for line in (Path(__file__).resolve().parents[1] / ".env.example").read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            example[key.strip()] = value.strip()
    import importlib
    import os

    import dotenv

    saved = {k: os.environ.pop(k, None) for k in ("GEMINI_MODEL", "GEMINI_LIGHT_MODEL", "GROQ_MODEL", "GROQ_LIGHT_MODEL")}
    real_load = dotenv.load_dotenv
    dotenv.load_dotenv = lambda *a, **k: False  # a developer's own .env must not influence this test
    try:
        fresh = importlib.reload(config)
        assert fresh.GEMINI_MODEL == example["GEMINI_MODEL"]
        assert fresh.GEMINI_LIGHT_MODEL == example["GEMINI_LIGHT_MODEL"]
        assert fresh.GROQ_MODEL == example["GROQ_MODEL"]
        assert fresh.GROQ_LIGHT_MODEL == example["GROQ_LIGHT_MODEL"]
    finally:
        dotenv.load_dotenv = real_load
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v
        importlib.reload(config)


# ── shared counters ───────────────────────────────────────────────────────────

@pytest.fixture
def fake_redis(monkeypatch):
    fakeredis = pytest.importorskip("fakeredis")
    server = fakeredis.FakeServer()

    class Backend(counters.RedisCounters):
        def __init__(self, url, prefix="research-agent:"):
            self._client = fakeredis.FakeRedis(server=server, decode_responses=True)
            self._prefix = prefix

    monkeypatch.setattr(counters, "RedisCounters", Backend)
    monkeypatch.setattr(counters, "_redis", None)
    monkeypatch.setenv("REDIS_URL", "redis://fake:6379/0")
    yield server
    counters.reset_for_tests()
    monkeypatch.setattr(counters, "_redis", None)


def test_deep_daily_limit_is_shared_by_two_workers(fake_redis, monkeypatch):
    """Two 'workers' = two independent module states sharing one Redis: together they still honour the limit."""
    monkeypatch.setenv("DEEP_DAILY_LIMIT", "2")
    assert limits.claim_deep_slot("u1")                       # worker A
    counters._redis = None                                    # worker B starts with its own client, same Redis
    assert limits.claim_deep_slot("u1")
    assert not limits.claim_deep_slot("u1")
    assert limits.claim_deep_slot("u2")


def test_mcp_call_budget_is_shared_and_refused_calls_are_not_counted(fake_redis, monkeypatch):
    monkeypatch.setenv("MCP_MAX_CALLS_PER_HOUR", "2")
    assert call_budget.allow("u1") and call_budget.allow("u1")
    assert not call_budget.allow("u1") and not call_budget.allow("u1")
    assert call_budget.allow("u2")


def test_redis_outage_degrades_to_per_process_counting(fake_redis, monkeypatch):
    monkeypatch.setenv("DEEP_DAILY_LIMIT", "1")
    assert limits.claim_deep_slot("u1")

    def down(*_a, **_k):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(counters._redis, "incr", down)
    monkeypatch.setattr(counters._redis, "decr", down)
    assert limits.claim_deep_slot("outage-user")              # still serves requests
    assert not limits.claim_deep_slot("outage-user")          # and still limits, per process


def test_memory_counters_expire():
    import time

    mem = counters.MemoryCounters()
    assert mem.incr("k", 1) == 1 and mem.incr("k", 1) == 2
    time.sleep(1.05)
    assert mem.incr("k", 1) == 1
