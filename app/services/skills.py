"""Skills: folders of instructions the agent can load on demand."""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("research_agent.skills")

MAX_SKILL_CHARS = 20_000
MAX_SKILLS = 40
MAX_DESCRIPTION_CHARS = 300
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


class SkillError(Exception):
    """A skill could not be found or read. The message is safe to show to the model."""


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    path: Path


def skills_dir() -> Path:
    configured = os.getenv("SKILLS_DIR", "").strip()
    return Path(configured) if configured else Path(__file__).resolve().parents[2] / "skills"


def parse_skill(text: str) -> tuple[dict[str, str], str]:
    """Split a SKILL.md into (front-matter fields, body). Raises SkillError when the front matter is missing."""
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    if not text.startswith("---\n"):
        raise SkillError("missing front matter (the file must start with a line of three dashes)")
    end = text.find("\n---", 4)
    if end == -1:
        raise SkillError("front matter is not closed with a line of three dashes")
    meta: dict[str, str] = {}
    for line in text[4:end].splitlines():
        if ":" in line and not line.lstrip().startswith("#"):
            key, _, value = line.partition(":")
            meta[key.strip().lower()] = value.strip().strip("\"'")
    body = text[end + 4:].lstrip("\n")
    return meta, body


def _load(folder: Path) -> tuple[Skill, str]:
    file = folder / "SKILL.md"
    if folder.is_symlink() or file.is_symlink() or not file.is_file():
        raise SkillError("no SKILL.md here")
    if file.stat().st_size > MAX_SKILL_CHARS * 4:
        raise SkillError("SKILL.md is too large")
    meta, body = parse_skill(file.read_text(encoding="utf-8-sig"))
    name, description = meta.get("name", ""), meta.get("description", "")
    if name != folder.name or not _NAME.match(name):
        raise SkillError(f"name {name!r} must equal the folder name and use lowercase letters, digits and '-'")
    if not description:
        raise SkillError("description is empty")
    if len(body) > MAX_SKILL_CHARS:
        raise SkillError(f"instructions are longer than {MAX_SKILL_CHARS:,} characters")
    return Skill(name, description[:MAX_DESCRIPTION_CHARS], file), body


def list_skills(root: Path | None = None) -> list[Skill]:
    """All valid skills, sorted by name. A broken skill is skipped with a warning; it never breaks the chat."""
    base = root or skills_dir()
    if not base.is_dir():
        return []
    found: list[Skill] = []
    for folder in sorted(base.iterdir(), key=lambda item: item.name):
        if folder.name.startswith((".", "_")) or not folder.is_dir():
            continue
        try:
            found.append(_load(folder)[0])
        except (SkillError, OSError, UnicodeDecodeError) as exc:
            logger.warning("skill %r skipped: %s", folder.name, exc)
        if len(found) >= MAX_SKILLS:
            logger.warning("more than %d skills: the rest are ignored", MAX_SKILLS)
            break
    return found


def read_skill(name: str, root: Path | None = None) -> str:
    """The instructions of one skill, by name. Raises SkillError (with the list of valid names) when it does not exist."""
    wanted = (name or "").strip().lower()
    base = root or skills_dir()
    if _NAME.match(wanted):
        try:
            return _load(base / wanted)[1]
        except (SkillError, OSError, UnicodeDecodeError):
            pass
    available = ", ".join(skill.name for skill in list_skills(base)) or "none"
    raise SkillError(f"There is no skill called {name!r}. Available skills: {available}.")
