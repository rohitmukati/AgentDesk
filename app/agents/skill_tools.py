"""`read_skill`: lets the agent load the instructions of a skill (skills/<name>/SKILL.md) before it does the work."""
from __future__ import annotations

import logging
import os
import threading
from typing import Any

from langchain_core.tools import StructuredTool

from app.agents.research.progress import emit_activity
from app.agents.tool_registry import ToolSpec
from app.agents.workspace_tools import PREVIEW_CHARS, workspace_tools_enabled
from app.services.skills import Skill, SkillError, list_skills, read_skill as load_skill

logger = logging.getLogger("research_agent.skill_tools")

MAX_READS_PER_ANSWER = 6

SKILLS_HEADER = """
- Skills (read_skill): IMPORTANT. Ready-made instructions written for exactly this environment (which libraries exist, how files
  are saved and previewed). If the user's request matches a skill below (an Excel/Word/PowerPoint file, a chart, a web page or
  small tool), your FIRST step is read_skill(name), before sandbox_run_python or workspace_create_file. Load it once, then
  follow it (including its way of checking the result). Do not load a skill for a simple question or a task no skill matches.
  The skills:"""


def skills_enabled() -> bool:
    return os.getenv("SKILLS_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}


def skills_section(skills: list[Skill]) -> str:
    return SKILLS_HEADER + "".join(f"\n  - {skill.name}: {skill.description}" for skill in skills) + "\n"


class _Reads:
    def __init__(self, config: Any = None):
        self.config = config
        self.count = 0
        self._lock = threading.Lock()

    def _card(self, name: str, status: str, detail: str, preview: str, number: int) -> None:
        emit_activity(self.config, activity_id=f"skill-{number}", stage="searching", title=f"Skill · {name}", detail=detail,
                      status=status, tool="Skills", tool_name="read_skill", call_id=f"skill-{number}", query=name[:80] or None,
                      preview=preview[:PREVIEW_CHARS] or None)

    def read(self, name: str) -> str:
        with self._lock:
            self.count += 1
            number = self.count
        if number > MAX_READS_PER_ANSWER:
            message = "You have loaded enough skills for this answer. Continue with what you have."
            self._card(name, "failed", message, message, number)
            return message
        try:
            body = load_skill(name)
        except SkillError as exc:
            self._card(name, "failed", str(exc), str(exc), number)
            return str(exc)
        self._card(name, "completed", f"Loaded {len(body):,} characters.", body, number)
        return f"Instructions of the skill {name.strip().lower()!r} (follow them for this task):\n\n{body}"


def skill_tool_specs(config: Any = None, root: Any = None) -> list[ToolSpec]:
    """The `read_skill` tool (an empty list when skills are off, the workspace is off, or there are no skills)."""
    if not skills_enabled():
        return []
    if not workspace_tools_enabled():
        logger.warning("SKILLS_ENABLED is on but WORKSPACE_TOOLS_ENABLED is off: read_skill is not offered")
        return []
    skills = list_skills(root)
    if not skills:
        logger.warning("SKILLS_ENABLED is on but no valid skill was found in %s: read_skill is not offered", root or "the skills folder")
        return []
    reads = _Reads(config)

    def read_skill(name: str) -> str:
        """Load the full instructions of a skill by its name (one of the skills listed in the system prompt)."""
        return reads.read(name)

    return [ToolSpec(StructuredTool.from_function(read_skill, name="read_skill"), skills_section(skills), "skills", 27)]
