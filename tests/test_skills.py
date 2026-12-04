"""Skills: file format, safety of the loader, the read_skill tool, gating, and the starter skills in the repo."""
from pathlib import Path

import pytest

from app.agents import skill_tools as st
from app.agents.sandbox_tools import chat_extra_tools
from app.services import skills as sk
from tests.test_sandbox import CONV, OWNER  # noqa: F401

GOOD = "---\nname: {name}\ndescription: {desc}\n---\n\n# Title\nDo the work.\n"


def make(root: Path, name: str, text: str | None = None, desc: str = "Does a thing.") -> Path:
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(text if text is not None else GOOD.format(name=name, desc=desc), encoding="utf-8")
    return folder


@pytest.fixture
def root(tmp_path):
    return tmp_path / "skills"


# ── service ───────────────────────────────────────────────────────────────────────────────────────────────────
def test_lists_valid_skills_sorted_and_reads_the_body_without_front_matter(root):
    make(root, "zeta")
    make(root, "alpha", desc="Alpha skill.")
    skills = sk.list_skills(root)
    assert [s.name for s in skills] == ["alpha", "zeta"]
    assert skills[0].description == "Alpha skill."
    body = sk.read_skill("alpha", root)
    assert body.startswith("# Title") and "name:" not in body


def test_windows_line_endings_and_bom_are_accepted(root):
    make(root, "win", text="\ufeff" + GOOD.format(name="win", desc="Windows file.").replace("\n", "\r\n"))
    assert [s.name for s in sk.list_skills(root)] == ["win"]
    assert "Do the work." in sk.read_skill("win", root)


@pytest.mark.parametrize("text", [
    "no front matter at all",
    "---\nname: bad\ndescription: never closed\n",
    "---\nname: other-name\ndescription: name differs from folder\n---\nbody",
    "---\nname: bad\ndescription:\n---\nbody",
    "---\nname: bad\n---\nbody",
])
def test_broken_skills_are_skipped_not_fatal(root, text):
    make(root, "bad", text=text)
    make(root, "ok")
    assert [s.name for s in sk.list_skills(root)] == ["ok"]


def test_oversize_hidden_and_non_folder_entries_are_skipped(root):
    make(root, "big", text=GOOD.format(name="big", desc="x") + "a" * (sk.MAX_SKILL_CHARS + 10))
    make(root, ".hidden")
    make(root, "_draft")
    (root / "notes.txt").write_text("not a skill")
    make(root, "ok")
    assert [s.name for s in sk.list_skills(root)] == ["ok"]


def test_long_description_is_cut(root):
    make(root, "long", desc="d" * 1000)
    assert len(sk.list_skills(root)[0].description) == sk.MAX_DESCRIPTION_CHARS


def test_symlinked_skill_is_skipped(root, tmp_path):
    outside = tmp_path / "outside"
    make(outside, "evil")
    root.mkdir()
    try:
        (root / "evil").symlink_to(outside / "evil", target_is_directory=True)
    except OSError:
        pytest.skip("symlinks not allowed here")
    assert sk.list_skills(root) == []


@pytest.mark.parametrize("name", ["../secret", "a/b", "..", "", "A B", "x" * 80, "alpha\\beta", "/etc/passwd"])
def test_a_skill_can_only_be_asked_for_by_plain_name(root, name):
    make(root, "alpha")
    with pytest.raises(sk.SkillError) as error:
        sk.read_skill(name, root)
    assert "Available skills: alpha" in str(error.value)


def test_name_lookup_ignores_case_and_spaces(root):
    make(root, "alpha")
    assert "Do the work." in sk.read_skill("  Alpha ", root)


def test_missing_folder_means_no_skills(tmp_path):
    assert sk.list_skills(tmp_path / "nothing") == []


# ── tool ──────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def on(monkeypatch, root):
    monkeypatch.setenv("SKILLS_ENABLED", "true")
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "true")
    monkeypatch.setenv("SKILLS_DIR", str(root))
    make(root, "alpha", desc="Alpha things.")
    make(root, "beta", desc="Beta things.")
    return root


def test_one_tool_and_a_prompt_section_with_every_description(on):
    specs = st.skill_tool_specs()
    assert [s.name for s in specs] == ["read_skill"]
    assert "alpha: Alpha things." in specs[0].section and "beta: Beta things." in specs[0].section
    assert "read_skill(name)" in specs[0].section


def test_read_skill_returns_instructions_and_unknown_name_lists_valid_ones(on):
    tool = st.skill_tool_specs()[0].tool
    assert "Do the work." in tool.invoke({"name": "alpha"})
    answer = tool.invoke({"name": "gamma"})
    assert "no skill called" in answer and "alpha, beta" in answer


def test_reads_per_answer_are_limited(on):
    tool = st.skill_tool_specs()[0].tool
    for _ in range(st.MAX_READS_PER_ANSWER):
        assert "Do the work." in tool.invoke({"name": "alpha"})
    assert "enough skills" in tool.invoke({"name": "alpha"})


def test_cards_are_emitted_for_success_and_failure(on, monkeypatch):
    cards = []
    monkeypatch.setattr(st, "emit_activity", lambda config, **kw: cards.append(kw))
    tool = st.skill_tool_specs()[0].tool
    tool.invoke({"name": "alpha"})
    tool.invoke({"name": "nope"})
    assert [(c["title"], c["status"]) for c in cards] == [("Skill · alpha", "completed"), ("Skill · nope", "failed")]
    assert all(c["tool"] == "Skills" and c["tool_name"] == "read_skill" for c in cards)


def test_off_by_default_and_needs_the_workspace_tools_and_at_least_one_skill(monkeypatch, root):
    make(root, "alpha")
    monkeypatch.setenv("SKILLS_DIR", str(root))
    monkeypatch.delenv("SKILLS_ENABLED", raising=False)
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "true")
    assert st.skill_tool_specs() == []
    monkeypatch.setenv("SKILLS_ENABLED", "true")
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "false")
    assert st.skill_tool_specs() == []
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "true")
    assert len(st.skill_tool_specs()) == 1
    monkeypatch.setenv("SKILLS_DIR", str(root / "empty"))
    assert st.skill_tool_specs() == []


def test_read_skill_joins_the_chat_tools_without_touching_the_others(on, tmp_path, monkeypatch):
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path / "ws"))
    monkeypatch.setenv("SANDBOX_ENABLED", "false")
    names = [spec.name for spec in chat_extra_tools(OWNER, CONV)]
    assert "read_skill" in names and "workspace_list_files" in names


# ── the starter skills that ship with the project ─────────────────────────────────────────────────────────────
REPO_SKILLS = Path(__file__).resolve().parents[1] / "skills"


def test_every_shipped_skill_is_valid():
    found = {s.name for s in sk.list_skills(REPO_SKILLS)}
    folders = {p.name for p in REPO_SKILLS.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))}
    assert found == folders, f"invalid skill folders: {folders - found}"
    assert {"charts", "excel-workbooks", "word-documents", "powerpoint-decks", "html-pages"} <= found
