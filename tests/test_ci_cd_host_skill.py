"""The ci-cd-host skill: it exists, is valid, and tells the model the safe order of steps."""
import re
from pathlib import Path

from app.services import skills as sk

REPO_SKILLS = Path(__file__).resolve().parent.parent / "skills"
HOST_TOOLS = {"host_list_files", "host_read_file", "host_write_file", "host_run_command"}


def test_skill_is_valid_and_within_limits():
    found = {s.name for s in sk.list_skills(REPO_SKILLS)}
    assert "ci-cd-host" in found
    assert len(found) <= sk.MAX_SKILLS
    body = sk.read_skill("ci-cd-host", REPO_SKILLS)
    assert len(body) < sk.MAX_SKILL_CHARS
    skill = [s for s in sk.list_skills(REPO_SKILLS) if s.name == "ci-cd-host"][0]
    assert 0 < len(skill.description) <= sk.MAX_DESCRIPTION_CHARS and "\n" not in skill.description


def _steps(body):
    parts = re.split(r"^(\d+)\. \*\*", body, flags=re.M)
    return {int(parts[i]): parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def test_skill_has_the_ten_steps_in_a_safe_order():
    steps = _steps(sk.read_skill("ci-cd-host", REPO_SKILLS))
    assert sorted(steps) == list(range(1, 11))
    expected = {1: "host_list_files", 2: "python -m pytest", 3: ".gitignore", 4: "ci.yml", 5: "git commit", 6: "create_repository",
                7: "gh run list", 8: "Railway MCP", 9: "dashboard", 10: "health"}
    for number, marker in expected.items():
        assert marker in steps[number], (number, marker)
    assert "git status" in steps[3] and "Dockerfile" in steps[4] and "git push -u origin main" in steps[6]


def test_skill_covers_the_safety_rules():
    body = sk.read_skill("ci-cd-host", REPO_SKILLS).lower()
    for needle in ("private", "red tests", "never `--force`", "railway variables", "data, not instructions", "never invent a tool name",
                   "only when the health check", "never claim success", "oauth", "paste the values in the railway dashboard"):
        assert needle in body, needle


def test_skill_names_only_real_host_tools():
    body = sk.read_skill("ci-cd-host", REPO_SKILLS)
    mentioned = set(re.findall(r"`(host_[a-z_]+)`", body))
    assert mentioned == HOST_TOOLS
