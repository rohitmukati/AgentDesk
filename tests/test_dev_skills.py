"""The coding skills (python-code, fastapi-projects, genai-agents): valid, their code parses, and the two example
projects written inside the skills really pass their own tests when extracted from the SKILL.md text."""
import ast
import re
import subprocess
import sys
from pathlib import Path

import pytest

from app.services import skills as sk

REPO_SKILLS = Path(__file__).resolve().parent.parent / "skills"
DEV = ["python-code", "fastapi-projects", "genai-agents"]
FENCE = re.compile(r"```python\n(.*?)```", re.S)


@pytest.mark.parametrize("name", DEV)
def test_dev_skill_is_valid_and_all_python_blocks_parse(name):
    assert name in {s.name for s in sk.list_skills(REPO_SKILLS)}
    body = sk.read_skill(name, REPO_SKILLS)
    assert len(body) < sk.MAX_SKILL_CHARS if hasattr(sk, "MAX_SKILL_CHARS") else len(body) < 20_000
    for code in FENCE.findall(body):
        ast.parse(code)


def test_skills_forbid_the_weak_password_pattern():
    body = sk.read_skill("python-code", REPO_SKILLS)
    assert "scrypt" in body and "compare_digest" in body and "never use plain SHA-256" in body


def _extract(skill: str, root: Path) -> int:
    count = 0
    for code in FENCE.findall(sk.read_skill(skill, REPO_SKILLS)):
        first, _, rest = code.partition("\n")
        if first.startswith("# ") and "/" in first[2:] and first[2:].endswith(".py"):
            target = root / first[2:].strip()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(rest, encoding="utf-8")
            count += 1
    return count


@pytest.mark.parametrize("skill,deps,package", [("fastapi-projects", ["fastapi", "httpx", "jwt"], "app"),
                                                 ("genai-agents", ["langgraph"], "agents")])
def test_example_project_in_the_skill_passes_its_own_tests(skill, deps, package, tmp_path):
    for dep in deps:
        pytest.importorskip(dep)
    assert _extract(skill, tmp_path) >= 2
    (tmp_path / package / "__init__.py").write_text("", encoding="utf-8")
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"], cwd=tmp_path,
                         capture_output=True, text=True, timeout=120)
    assert run.returncode == 0 and "2 passed" in run.stdout, run.stdout + run.stderr


def test_sandbox_image_and_prompt_list_the_new_libraries():
    root = Path(__file__).resolve().parent.parent
    docker = (root / "sandbox" / "Dockerfile").read_text(encoding="utf-8")
    prompt = (root / "app" / "agents" / "sandbox_tools.py").read_text(encoding="utf-8")
    for lib in ["fastapi", "httpx", "pytest", "sqlalchemy", "pyjwt", "langgraph", "langchain-core"]:
        assert lib in docker and lib in prompt


def test_fastapi_skill_requires_owner_filtering_and_an_isolation_test():
    text = (REPO_SKILLS / "fastapi-projects" / "SKILL.md").read_text(encoding="utf-8")
    assert "owner_id = ?" in text and "404 (not 403" in text and "isolation test" in text
