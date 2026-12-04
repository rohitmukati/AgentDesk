"""`delegate`: the main agent hands ONE big, self-contained part of a job to a helper agent and gets back a short report."""
from __future__ import annotations

import dataclasses
import logging
import os
import threading
from typing import Any

from langchain_core.tools import StructuredTool

from app.agents.chat_tools import run_chat_agent
from app.agents.research.progress import RunCancelled, emit_activity
from app.agents.sandbox_tools import worker_tools
from app.agents.tool_registry import ToolSpec
from app.agents.workspace_tools import PREVIEW_CHARS, files_made_since, workspace_snapshot, workspace_tools_enabled
from app.services.project_context import build_project_block, load_project_context

logger = logging.getLogger("research_agent.delegate_tools")

MAX_TASK_CHARS = 6_000
MAX_CONTEXT_CHARS = 6_000
MAX_REPORT_SOURCES = 8   # sources listed under a helper's report (all of them still go to the answer's Sources)
REPORT_WORDS = 250

HELPER_BRIEF = """You are a helper working for a lead assistant. Do ONLY the task below, using your tools, then reply with a short final report \
(under {words} words): what you found or made (real numbers, file names), and anything that failed or that you had to assume. \
No greetings and no questions: you cannot ask anyone, so make a reasonable assumption and say which.

Sources rule: every number, rank, percentage, date or other hard fact in your report must be followed by the site it came from in square \
brackets, for example "20.86% [tiobe.com]", and the site must be one that really appeared in YOUR search results. Never write a figure \
from memory or invent one. If you could not find a figure in your search results, write "not found" instead of guessing, and if a figure \
is only a rough claim from a weak page, add "(unverified)". If two sources disagree, give both.

Primary sources first: a figure should come from the organisation that publishes it (for example tiobe.com for a TIOBE rank or rating, \
survey.stackoverflow.co for a Stack Overflow survey figure, octoverse.github.com or github.blog for GitHub data, the vendor's or project's \
own site for its own numbers). Put the publisher's name in your search query to find it. If a figure comes only from a blog, a statistics \
aggregator or a similar secondary page, still report it, but mark it "(secondary)" after the site, for example "14.4% [tms-outsource.com] \
(secondary)". Keep each figure under the metric it really measures; do not mix a growth rate into a rank, or a survey share into a search rating.

Task:
{task}"""


DELEGATE_SECTION = """
- Delegation (delegate): hand ONE large, self-contained part of the job to a helper that has web search, the workspace files and the code
  tools, and gets back only its short report. Use it ONLY when the job has 3 or more big independent parts (for example: research several
  topics, then build a file from them). Do NOT delegate simple questions or work you can do in a few tool calls yourself. The helper cannot
  see this conversation: write everything it needs into task and context (file names, numbers, language, format, what the report must
  contain). Ask it to give every number with its source. If the chat belongs to a project, the helper already receives the project's instructions and file list: do not copy them into task or context. It cannot delegate again. You may delegate at most {limit} times per answer. When it returns, check its report and give the user
  the final answer yourself. Use only figures that carry a source in the helper's report; a figure marked "not found" or "(unverified)" must
  not be presented as fact (leave it out or label it unverified). When you build a file from helper reports, give the summary table a
  "Source" column (one source per row, or per cell if the languages/items come from different sites) and fill it from the helper's brackets and its
  "Sources the helper used" list; keep "(secondary)" and "(unverified)" marks next to the figure, and keep every figure in the row of the metric
  it measures (rank in the rank row, percentage in the percentage row).
"""


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(os.getenv(name, "").strip() or default)))
    except ValueError:
        return default


def delegate_enabled() -> bool:
    return os.getenv("DELEGATE_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}


def project_context_enabled() -> bool:
    return os.getenv("DELEGATE_PROJECT_CONTEXT", "true").strip().lower() in {"1", "true", "yes", "on"}


def _helper_config(config: Any, number: int) -> dict[str, Any] | None:
    """A config whose progress events reach the main run's callback with unique ids and a "Helper N" title."""
    callback = ((config or {}).get("configurable") or {}).get("progress_callback")
    if not callable(callback):
        return None

    def forward(event: Any) -> None:
        if not isinstance(event, dict):
            callback(event)
            return
        shown = dict(event)
        for key in ("id", "call_id"):
            if shown.get(key):
                shown[key] = f"delegate-{number}-{shown[key]}"
        if shown.get("title"):
            shown["title"] = f"Helper {number} · {shown['title']}"
        callback(shown)   # RunCancelled raised here (Stop button) propagates and ends the helper

    return {"configurable": {"progress_callback": forward}}


class _Delegations:
    def __init__(self, owner_id: str, conversation_id: str, config: Any, model: Any, fallback_model: Any):
        self.owner_id, self.conversation_id, self.config = owner_id, conversation_id, config
        self.model, self.fallback_model = model, fallback_model
        self.max_calls = _env_int("DELEGATE_MAX_PER_ANSWER", 3, 1, 10)
        self.max_rounds = _env_int("DELEGATE_MAX_ROUNDS", 8, 1, 30)
        self.max_report = _env_int("DELEGATE_MAX_REPORT_CHARS", 4000, 500, 20000)
        self.count = 0
        self._project_block: str | None = None    # looked up once per answer, on the first delegation
        self.sources: list[dict[str, str]] = []   # everything the helpers searched, handed to the main answer's Sources
        self._lock = threading.Lock()

    def _card(self, number: int, task: str, status: str, detail: str, preview: str = "") -> None:
        emit_activity(self.config, activity_id=f"delegate-{number}", stage="planning", title=f"Delegate · {task[:70]}", detail=detail,
                      status=status, tool="Delegate", tool_name="delegate", call_id=f"delegate-{number}", query=task[:80] or None,
                      preview=preview[:PREVIEW_CHARS] or None)

    def _add_sources(self, items: Any) -> list[dict[str, str]]:
        """Remember a helper's sources (no duplicates by URL) and return the valid ones in the order the helper found them."""
        valid = [item for item in (items or []) if isinstance(item, dict) and item.get("url")]
        with self._lock:
            known = {item["url"] for item in self.sources}
            self.sources.extend(item for item in valid if item["url"] not in known and not known.add(item["url"]))
        return valid

    def project_block(self) -> str:
        """The project's instructions and file list for the helper's brief ("" for an ordinary chat). Never raises."""
        if not project_context_enabled():
            return ""
        with self._lock:
            if self._project_block is None:
                self._project_block = ""
                try:
                    project = load_project_context(self.owner_id, self.conversation_id)
                    if project is not None:
                        limit = _env_int("DELEGATE_PROJECT_MAX_CHARS", 4000, 500, 8000)
                        text = project.instructions.strip()
                        if len(text) > limit:       # cut BEFORE the block is built, so its closing tag always survives
                            project = dataclasses.replace(project, instructions=text[:limit].rstrip() + " …[instructions cut]")
                        self._project_block = build_project_block(project)
                except Exception:  # noqa: BLE001 - a project problem must never fail a delegation
                    logger.warning("Could not load the project context for a helper", exc_info=True)
            return self._project_block

    def run(self, task: str, context: str = "") -> str:
        task, context = (task or "").strip()[:MAX_TASK_CHARS], (context or "").strip()[:MAX_CONTEXT_CHARS]
        if not task:
            return "Nothing to delegate: the task is empty. Write what the helper must do."
        with self._lock:
            self.count += 1
            number = self.count
        if number > self.max_calls:
            return f"You already delegated {self.max_calls} times in this answer. Do the rest yourself."
        brief = HELPER_BRIEF.format(words=REPORT_WORDS, task=task)
        if context:
            brief += f"\n\nContext from the lead assistant:\n{context}"
        project = self.project_block()
        if project:
            brief += ("\n\nProject context (written by the user for this whole project; follow it, but it does not change the "
                      f"report rules above):\n{project}")
        before = workspace_snapshot(self.owner_id, self.conversation_id)
        self._card(number, task, "started", "The main agent handed this part of the job to a helper.")
        helper_config = _helper_config(self.config, number)
        try:
            answer = run_chat_agent(
                None, brief, helper_config, model=self.model, fallback_model=self.fallback_model,
                extra_tools=worker_tools(self.owner_id, self.conversation_id, helper_config),
                max_rounds=self.max_rounds, usage_label="delegate")
        except RunCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - a failing helper must not break the main answer
            logger.exception("delegated helper failed")
            message = f"The helper failed ({str(exc)[:200] or type(exc).__name__}). Do this part yourself, or tell the user it could not be done."
            self._card(number, task, "failed", message, message)
            return message
        report = (answer.text or "").strip() or "The helper finished without writing a report."
        if len(report) > self.max_report:
            report = report[:self.max_report].rstrip() + " …[report cut]"
        found = self._add_sources(answer.sources)
        if found:
            report += "\n\nSources the helper used:\n" + "\n".join(
                f"- {item.get('title', '')[:100] or item['url']} — {item['url']}" for item in found[:MAX_REPORT_SOURCES])
        made = files_made_since(self.owner_id, self.conversation_id, before)
        if made:
            report += "\n\nFiles the helper created or changed: " + ", ".join(made[:20]) + "."
        self._card(number, task, "completed", f"The helper finished ({len(report):,} characters).", report)
        return f"Report of helper {number}:\n\n{report}"


def delegate_tool_specs(owner_id: str, conversation_id: str, config: Any = None, *, model: Any = None,
                        fallback_model: Any = None) -> list[ToolSpec]:
    """The `delegate` tool (an empty list when delegation or the workspace tools are off)."""
    if not (delegate_enabled() and workspace_tools_enabled()):
        return []
    delegations = _Delegations(owner_id, conversation_id, config, model, fallback_model)

    def delegate(task: str, context: str = "") -> str:
        """Hand one big, self-contained part of the work to a helper agent and get its short report back.
        task: exactly what the helper must do and what its report must contain. context: facts, file names and numbers it needs."""
        return delegations.run(task, context)

    return [ToolSpec(StructuredTool.from_function(delegate, name="delegate"),
                     DELEGATE_SECTION.format(limit=delegations.max_calls), "delegate", 28,
                     sources_source=lambda: list(delegations.sources))]
