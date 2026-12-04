import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("update_readme_results", Path(__file__).resolve().parents[1] / "scripts" / "update_readme_results.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

README = f"intro\n\n{module.START}\n_placeholder_\n{module.END}\n\noutro\n"
RESULTS = "# Evaluation results\n\n*meta*\n\n## Quality\n\n| a | b |\n|---|---|\n| 1 | 2 |\n"


def test_results_replace_the_placeholder_and_nest_headings():
    out = module.inject(README, RESULTS)
    assert "_placeholder_" not in out and "| 1 | 2 |" in out
    assert "### Quality" in out and "# Evaluation results" not in out
    assert out.startswith("intro") and out.rstrip().endswith("outro")


def test_injection_is_idempotent():
    once = module.inject(README, RESULTS)
    assert module.inject(once, RESULTS) == once


def test_missing_markers_fail_loudly():
    with pytest.raises(ValueError):
        module.inject("no markers here", RESULTS)
