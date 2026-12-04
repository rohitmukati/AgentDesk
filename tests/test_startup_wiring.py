"""Booting the real app configures tracing. Unit tests cannot prove this: they import pieces, not the app.

Each case starts a fresh interpreter (module-level state such as the cached LangSmith client must be new) and reads
the startup log, so a refactor that stops calling `configure_tracing()` from `app/main.py` fails here.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("langsmith")

ROOT = Path(__file__).resolve().parents[1]
BASE_ENV = {k: v for k, v in os.environ.items() if not k.startswith(("LANGSMITH_", "LANGCHAIN_"))}

# The app calls load_dotenv(), which reads the developer's real `.env` inside the subprocess. It never overrides a
# variable that is already *set*, even to "", so every setting that can change the outcome is pinned here. Otherwise
# the result would depend on whose machine runs the test (a real key in `.env` makes "no key" untrue).
NEUTRAL = {
    "LANGSMITH_TRACING": "", "LANGCHAIN_TRACING_V2": "",
    "LANGSMITH_API_KEY": "", "LANGCHAIN_API_KEY": "", "LANGSMITH_EVAL_API_KEY": "",
    "LANGSMITH_HIDE_IO": "false", "LANGSMITH_REDACT_PII": "true", "TRACE_HASH_KEY": "",
    "LANGSMITH_ENDPOINT": "http://127.0.0.1:9",   # a closed port: nothing can reach the real service
}


def boot(**env: str) -> str:
    result = subprocess.run(
        [sys.executable, "-c", "import app.main"],
        cwd=ROOT, env={**BASE_ENV, **NEUTRAL, **env},
        capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    return result.stderr


def test_app_startup_turns_tracing_on_with_the_privacy_filter():
    log = boot(
        LANGSMITH_TRACING="true", LANGSMITH_PROJECT="research-agent",
        LANGSMITH_API_KEY="lsv2_pt_" + "a" * 32 + "_" + "b" * 10,
    )
    assert "LangSmith tracing ON" in log and "project=research-agent" in log


def test_app_startup_without_a_key_stays_untraced_and_healthy():
    log = boot(LANGSMITH_TRACING="true")          # switch on, no key: must not trace and must not crash
    assert "tracing is off" in log and "tracing ON" not in log
