import asyncio
import json
import logging
import re
import threading
import time
from typing import Any, AsyncIterator
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from starlette.concurrency import run_in_threadpool

from app.agents.orchestrator.prompts import CHAT_RESPONSE_PROMPT, MEMORY_SUMMARY_PROMPT
from app.agents.research.deep.engine import deep_engine_available
from app.agents.research.deep.limits import claim_deep_slot
from app.agents.research.progress import RunCancelled
from app.api.schemas import AgentRequest, AgentResponse, AttachmentInfo, PromptUsageReport, SourceItem
from app.core.config import ALLOW_SERVER_KEY_FALLBACK, GOOGLE_API_KEY, TAVILY_API_KEY, env_bool
from app.core.request_keys import ProviderKeys, server_keys, set_request_keys
from app.services import api_key_service, connector_service
from app.services.connector_approval import ApprovalGate
from app.agents.chat_tools import ResearchUnavailable, run_chat_agent, tools_available
from app.agents.messages import build_user_message
from app.agents.sandbox_tools import chat_extra_tools, sandbox_tools_available
from app.agents.workspace_tools import files_made_since, save_uploads, workspace_snapshot, workspace_tools_enabled
from app.agents.research_tool import run_research_task
from app.services.tool_log import ToolCardLog
from app.services.connector_runtime import begin_connectors, current_connectors, end_connectors
from app.services import file_service
from app.services.export_service import (
    detect_export_formats, export_hint, infer_export_title, is_format_only_request, remaining_export_formats,
)
from app.llm.usage import (
    UsageSession, begin_usage_session, end_usage_session, usage_step,
)
from app.llm.pricing import annotate_cost
from app.services.project_context import load_project_context, with_project
from app.services.user_memory import get_memory_store, learn_from_message, memory_enabled, with_memory
from app.observability import run_config
from app.services.chat_memory import (
    ChatMemoryStore,
    ConversationNotFoundError,
    get_chat_store,
)

logger = logging.getLogger("research_agent.agent")

AGENT_AUTO_RESEARCH = env_bool("AGENT_AUTO_RESEARCH", False)
GRAPH_RECURSION_LIMIT = 50
RECENT_TURNS_TO_KEEP = 5
RECENT_MESSAGES_TO_KEEP = RECENT_TURNS_TO_KEEP * 2
MAX_SUMMARY_CHARS = 12000
MAX_CONTEXT_MESSAGE_CHARS = 2600
STREAM_HEARTBEAT_INTERVAL_SECONDS = 15.0


_RESEARCH_HINTS = re.compile(
    r"\b(research|search|web|latest|current|currently|news|today|recent|compare|comparison|versus|vs|"
    r"sources?|cite|citations?|fact[- ]?check|price|pricing|release|202\d|find me|look up|google)\b",
    re.IGNORECASE,
)
_SMALL_TALK = re.compile(
    r"^\s*(h+i+|h+e+l+o+|h+e+y+|hy+|hii+|yo+|sup|namaste|namaskar|good\s+(morning|afternoon|evening|night)|"
    r"gm|gn|thanks?|thank\s*you|thx|ty|ok(ay)?|k|cool|nice|great|bye|goodbye|see\s*you|"
    r"how\s+are\s+you|how\s*r\s*u|what'?s\s+up|wassup|who\s+are\s+you|kaise\s+ho|kya\s+haal|"
    r"kya\s+hal|kaisa\s+hai|aur\s+bata|shukriya|dhanyavaad|dhanyawad)"
    r"(\s+(h+i+|h+e+l+o+|h+e+y+|there|claude|bot|buddy|bro|yaar|dost|sir|mam|everyone|all|bhai|ji|you|ho|hai))*"
    r"\s*[!.?,😊🙏👋]*\s*$",
    re.IGNORECASE,
)


def is_casual_chat(query: str) -> bool:
    """Cheap, conservative check for greetings/small talk so we can skip the routing LLM call."""
    text = (query or "").strip()
    if not text or len(text) > 60 or _RESEARCH_HINTS.search(text):
        return False
    return bool(_SMALL_TALK.match(text))


_background_tasks: set[asyncio.Task] = set()
_summaries_in_flight: set[str] = set()


def schedule_summary_refresh(store: ChatMemoryStore, conversation_id: str) -> None:
    """Summarize older turns after the reply is delivered, so it never delays the next answer."""
    if conversation_id in _summaries_in_flight:
        return
    _summaries_in_flight.add(conversation_id)

    async def runner() -> None:
        # This maintenance task starts after a prompt report may have been finalized; don't
        # inherit that prompt's usage context and accidentally append a late summary call.
        usage_token = begin_usage_session(None)
        try:
            await prepare_conversation_context(store, conversation_id)
        except Exception:
            logger.exception("Background conversation summarization failed")
        finally:
            end_usage_session(usage_token)
            _summaries_in_flight.discard(conversation_id)

    task = asyncio.create_task(runner())
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def _load_user_memories(owner_id: str) -> list[dict[str, Any]]:
    """The user's saved preferences/facts. Best-effort: a missing table or outage just means no memory this turn."""
    if not memory_enabled():
        return []
    try:
        return await run_in_threadpool(get_memory_store().list, owner_id)
    except Exception:  # noqa: BLE001
        logger.debug("User memory unavailable", exc_info=True)
        return []


def schedule_memory_update(owner_id: str, message: str) -> None:
    """Learn new preferences from this message after the reply is delivered (never delays or fails the answer)."""
    if not memory_enabled():
        return

    async def runner() -> None:
        usage_token = begin_usage_session(None)  # a late extraction call must not be added to the finished prompt's report
        try:
            await learn_from_message(get_memory_store(), owner_id, message)
        except Exception:  # noqa: BLE001
            logger.debug("Background memory update failed", exc_info=True)
        finally:
            end_usage_session(usage_token)

    task = asyncio.create_task(runner())
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


def missing_configuration() -> list[str]:
    missing = []
    if not GOOGLE_API_KEY:
        missing.append("GOOGLE_API_KEY")
    if not TAVILY_API_KEY:
        missing.append("TAVILY_API_KEY")
    return missing


def require_configuration() -> None:
    missing = missing_configuration()
    if missing:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "message": "The agent is not configured yet. Add the required API keys to .env and restart.",
                "missing_configuration": missing,
            },
        )


def resolve_request_keys(owner_id: str) -> ProviderKeys | None:
    """Effective provider keys for this user: their own key per provider, else the server key
    (only when ALLOW_SERVER_KEY_FALLBACK is on). None means "use the server's .env as before"."""
    user_keys = api_key_service.load_user_keys(owner_id)
    if not user_keys and ALLOW_SERVER_KEY_FALLBACK:
        require_configuration()
        return None

    fallback = server_keys() if ALLOW_SERVER_KEY_FALLBACK else ProviderKeys()
    keys = ProviderKeys(
        google=user_keys.get("google") or fallback.google,
        groq=user_keys.get("groq") or fallback.groq,
        tavily=user_keys.get("tavily") or fallback.tavily,
    )
    missing = [
        api_key_service.PROVIDER_LABELS[provider]
        for provider in api_key_service.REQUIRED_PROVIDERS
        if not getattr(keys, provider)
    ]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_428_PRECONDITION_REQUIRED,
            detail=f"Add your {' and '.join(missing)} API key in Settings → API keys to use the agent.",
        )
    return keys


def _content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts)
    return "" if content is None else str(content)


def _context_message(context: str, query: str) -> str:
    if not context.strip():
        return query
    return (
        "Conversation memory and recent history (use only when relevant; the current user message takes priority):\n"
        f"{context}\n\nCurrent user message:\n{query}"
    )


def _attachment_infos(request: AgentRequest) -> list[AttachmentInfo]:
    """The metadata (never the content) of the files attached to this request, for the response and the saved turn."""
    return [AttachmentInfo(**item.info()) for item in request.prepared_attachments()]


def _transcript(messages: list[dict[str, Any]]) -> str:
    parts = []
    for message in messages:
        role = "User" if message["role"] == "user" else "Assistant"
        content = str(message.get("content", ""))
        if len(content) > MAX_CONTEXT_MESSAGE_CHARS:
            content = content[:MAX_CONTEXT_MESSAGE_CHARS] + " …[message truncated for memory]"
        parts.append(f"{role}: {content}")
    return "\n\n".join(parts)


async def _summarize_history(previous_summary: str, messages: list[dict[str, Any]]) -> str:
    transcript = _transcript(messages)
    try:
        from langchain_core.messages import HumanMessage, SystemMessage
        from app.llm.gemini import light_llm

        with usage_step("summary"):
            response = await light_llm.ainvoke(
                [
                    SystemMessage(content=MEMORY_SUMMARY_PROMPT),
                    HumanMessage(content=(
                        f"Existing summary:\n{previous_summary or '(none)'}\n\n"
                        f"Earlier conversation turns to incorporate into the summary:\n{transcript}\n\n"
                        "Return the updated running summary."
                    )),
                ],
                config={"run_name": "research_agent.memory_summary", "tags": ["research-agent", "memory-summary"]},
            )
        summary = _content_to_text(getattr(response, "content", "")).strip()
        if summary:
            return summary[:MAX_SUMMARY_CHARS]
    except Exception:
        logger.exception("Conversation summarization failed; using a compact transcript fallback")

    fallback = "\n\n".join(part for part in [previous_summary, "Earlier conversation notes:\n" + transcript] if part)
    return fallback[-MAX_SUMMARY_CHARS:]


async def prepare_conversation_context(
    store: ChatMemoryStore,
    conversation_id: str,
    summarize: bool = True,
) -> str:
    summary, summarized_through_id, messages = await run_in_threadpool(
        store.get_context_snapshot,
        conversation_id,
    )
    archive_count = max(0, len(messages) - RECENT_MESSAGES_TO_KEEP) if summarize else 0
    if archive_count:
        to_summarize = messages[:archive_count]
        updated_summary = await _summarize_history(summary, to_summarize)
        if updated_summary:
            summarized_through_id = int(to_summarize[-1]["id"])
            await run_in_threadpool(
                store.update_summary,
                conversation_id,
                updated_summary,
                summarized_through_id,
            )
            summary = updated_summary
            messages = messages[archive_count:]

    sections = []
    if summary.strip():
        sections.append("Rolling summary of older conversation:\n" + summary.strip())
    if messages:
        sections.append(
            "Recent conversation (up to the last five completed user/assistant turns; oldest first):\n"
            + _transcript(messages[-RECENT_MESSAGES_TO_KEEP:])
        )
    return "\n\n".join(sections)


def _validated_sources(result: dict[str, Any]) -> list[SourceItem]:
    sources = []
    for source in result.get("sources", []) or []:
        try:
            sources.append(SourceItem.model_validate(source))
        except (TypeError, ValueError):
            logger.warning("Skipping invalid research source")
    return sources


def _response_from_result(
    request_id: UUID,
    conversation_id: str,
    query: str,
    result: dict[str, Any],
    elapsed_ms: int,
) -> AgentResponse:
    final_response = result.get("final_response")
    if not isinstance(final_response, str) or not final_response.strip():
        raise ValueError("The agent finished without a usable final response.")
    exports = remaining_export_formats(detect_export_formats(query), result.get("created_files"))
    return AgentResponse(
        request_id=request_id,
        conversation_id=UUID(conversation_id),
        query=query,
        route=result.get("route"),
        final_response=final_response.strip(),
        sources=_validated_sources(result),
        research_attempts=int(result.get("research_attempts", 0) or 0),
        review_approved=result.get("review_approved"),
        review_summary=result.get("review_summary"),
        requested_exports=exports,
        export_title=infer_export_title(query, final_response) if exports else None,
        elapsed_ms=elapsed_ms,
        engine_used=result.get("engine_used") if result.get("route") == "research" else None,
    )


def _find_previous_report(store: ChatMemoryStore, owner_id: str, conversation_id: str) -> dict[str, Any] | None:
    """Find the latest report in this user's conversation for a format-only follow-up."""
    try:
        messages, _ = store.get_messages(owner_id, conversation_id, limit=100)
    except Exception:
        logger.debug("Could not read chat history for artifact conversion", exc_info=True)
        return None

    assistants = [message for message in messages if message.get("role") == "assistant"]
    # New messages retain the source report explicitly, so chained conversions never convert
    # the previous 'Done — converted...' confirmation into a document.
    for message in reversed(assistants):
        markdown = message.get("export_markdown")
        if isinstance(markdown, str) and len(markdown.strip()) >= 80:
            title = message.get("export_title") or infer_export_title(message.get("content", ""), markdown)
            return {
                "markdown": markdown,
                "title": str(title)[:80],
                "sources": _validated_sources({"sources": message.get("sources", [])}),
            }

    # Compatibility for chats created before this patch, whose message metadata did not yet
    # preserve export_markdown. Skip instructional answers that tell users to write a script.
    for message in reversed(assistants):
        markdown = str(message.get("content") or "").strip()
        if len(markdown) < 900:
            continue
        if re.search(r"option\s*1\s*:\s*generate.*(?:docx|word)|pip\s+install\s+python-docx|run this script", markdown, re.I):
            continue
        heading_count = len(re.findall(r"(?m)^\s*#{1,6}\s+\S", markdown))
        if heading_count < 2:
            continue
        if re.search(r"(?m)^\s*```(?:python|py)\s*$", markdown, re.I):
            continue
        return {
            "markdown": markdown,
            "title": infer_export_title(message.get("content", ""), markdown),
            "sources": _validated_sources({"sources": message.get("sources", [])}),
        }
    return None


def _conversion_confirmation(formats: list[str]) -> str:
    labels = {"pdf": "PDF", "docx": "Word document", "pptx": "PowerPoint", "csv": "CSV", "md": "Markdown"}
    names = [labels.get(fmt, fmt.upper()) for fmt in formats]
    if len(names) == 1:
        target = names[0]
    elif len(names) == 2:
        target = f"{names[0]} and {names[1]}"
    else:
        target = ", ".join(names[:-1]) + f", and {names[-1]}"
    return f"Done — I’ve prepared the previous report as {target}. It is ready to preview or download below."


def _record_requested_files(owner_id: str, response: AgentResponse) -> None:
    """Create the requested files and attach them to the current conversation."""
    markdown = response.export_markdown or response.final_response
    title = response.export_title or infer_export_title(response.query, markdown)
    for fmt in response.requested_exports:
        try:
            file_service.record_file(
                owner_id, str(response.conversation_id), fmt, title,
                markdown, [source.model_dump(mode="json") for source in response.sources],
            )
        except Exception:
            logger.warning("Could not record requested %s file", fmt, exc_info=True)


def _persist_response(store: ChatMemoryStore, response: AgentResponse, owner_id: str | None = None) -> None:
    export_markdown = response.export_markdown
    export_title = response.export_title
    if response.requested_exports and not export_markdown:
        export_markdown = response.final_response
    if response.requested_exports and not export_title:
        export_title = infer_export_title(response.query, export_markdown or response.final_response)
    store.append_turn(
        str(response.conversation_id),
        response.query,
        response.final_response,
        {
            "route": response.route,
            "sources": [source.model_dump(mode="json") for source in response.sources],
            "tool_calls": [call.model_dump(mode="json") for call in response.tool_calls],
            "research_attempts": response.research_attempts,
            "review_approved": response.review_approved,
            "review_summary": response.review_summary,
            "request_id": str(response.request_id),
            "elapsed_ms": response.elapsed_ms,
            "export_markdown": export_markdown,
            "export_title": export_title,
            # Only present when files were attached, so turns without attachments are stored exactly as before.
            **({"attachments": [item.model_dump(mode="json") for item in response.attachments]} if response.attachments else {}),
        },
    )
    if owner_id and response.usage is not None:
        save_usage = getattr(store, "save_usage_report", None)
        if callable(save_usage):
            try:
                save_usage(
                    owner_id,
                    str(response.conversation_id),
                    str(response.request_id),
                    response.usage.model_dump(mode="json"),
                )
            except Exception:
                # Usage telemetry must never turn a completed answer into a failed answer.
                logger.warning("Could not persist usage telemetry (request_id=%s)", response.request_id, exc_info=True)


def _attach_usage_report(response: AgentResponse, session: UsageSession) -> None:
    elapsed_ms = max(0, int((time.perf_counter() - session.started_at) * 1000))
    report = annotate_cost(session.report(elapsed_ms), force=True)
    response.usage = PromptUsageReport.model_validate(report)

    def metric_text(metric: str) -> str:
        value = report.get(f"{metric}_tokens")
        reported_calls = int(report.get(f"{metric}_tokens_reported_calls", 0) or 0)
        total_calls = int(report.get("total_calls", 0) or 0)
        if value is None or (reported_calls == 0 and total_calls > 0):
            return f"not provided ({reported_calls}/{total_calls} calls reported)"
        rendered = f"{int(value):,}"
        if reported_calls < total_calls:
            return f"{rendered} known ({reported_calls}/{total_calls} calls; partial)"
        return rendered

    reasoning_value = report.get("reasoning_tokens")
    reasoning_reported_calls = int(report.get("reasoning_tokens_reported_calls", 0) or 0)
    reasoning_derived_calls = int(report.get("reasoning_tokens_derived_calls", 0) or 0)
    total_calls = int(report.get("total_calls", 0) or 0)
    if reasoning_value is None:
        reasoning_text = f"not provided (0/{total_calls} calls known)"
    elif report.get("reasoning_tokens_complete", False):
        reasoning_text = f"{int(reasoning_value):,}"
        if reasoning_derived_calls:
            reasoning_text += f" ({reasoning_reported_calls} direct, {reasoning_derived_calls} derived)"
    else:
        known_reasoning_calls = reasoning_reported_calls + reasoning_derived_calls
        reasoning_text = (
            f"{int(reasoning_value):,} known ({known_reasoning_calls}/{total_calls} calls; partial; "
            f"{reasoning_derived_calls} derived)"
        )

    logger.info(
        "Prompt usage TOTAL: %d tracked LLM calls; input %s; output %s; total tokens %s%s; "
        "reasoning %s; searches %d; rewrites %d; Groq fallback %s; wall %dms; summed LLM-call time %dms",
        report["total_calls"],
        metric_text("input"),
        metric_text("output"),
        f"{report['total_tokens']:,}",
        " (partial)" if not report.get("total_tokens_complete", report["tokens_complete"]) else "",
        reasoning_text,
        report["search_count"],
        report["rewrite_attempts"],
        "yes" if report["fallback_used"] else "no",
        report["total_elapsed_ms"],
        report["llm_elapsed_ms"],
    )


def _claim_deep_research(owner_id: str) -> None:
    """Research always runs on the Deep Agent: check that it can run and count the run against the user's daily limit."""
    if not deep_engine_available():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Deep Research is unavailable (Deep Agents is disabled or not installed). Research was not started.",
        )
    if not claim_deep_slot(owner_id):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Your daily Deep Research limit has been reached. Research was not started.",
        )


def _run_main_agent_once(
    request: AgentRequest, owner_id: str, conversation_id: str, context: str, request_id: UUID, slot_claimed: bool,
) -> dict[str, Any]:
    """The non-streaming request through the SAME main agent loop the stream uses."""
    from langchain_core.messages import HumanMessage, SystemMessage

    runner = _research_runner(
        request, context, request_id=request_id, owner_id=owner_id, conversation_id=conversation_id,
        publish_progress=None, streaming=False, slot_claimed=slot_claimed)
    files_before: dict[str, tuple[int, float]] | None = None   # set once the message's own uploads are saved
    if request.research_mode == "deep":
        answer = run_chat_agent(None, request.query, None, research_runner=runner, force_research=True)
    else:
        message = _context_message(context, request.query + export_hint(detect_export_formats(request.query), code_tools=sandbox_tools_available()))
        session = current_connectors()
        attachments = request.prepared_attachments()
        save_uploads(owner_id, conversation_id, attachments)   # kept in the chat's workspace for later messages
        files_before = workspace_snapshot(owner_id, conversation_id)
        casual = is_casual_chat(request.query) and not attachments   # a message with files is never small talk
        if not casual and (tools_available(session) or workspace_tools_enabled()):
            answer = run_chat_agent(session, message, None, think=request.think, select_query=request.query,
                                    research_runner=runner, allow_auto_research=AGENT_AUTO_RESEARCH,
                                    attachments=attachments,
                                    extra_tools=chat_extra_tools(owner_id, conversation_id))
        else:
            from app.agents.chat_tools import ChatAnswer
            from app.llm.gemini import light_llm, think_llm

            with usage_step("writer"):
                reply = (think_llm if request.think else light_llm).invoke(
                    [SystemMessage(content=CHAT_RESPONSE_PROMPT), build_user_message(message, attachments)])
            answer = ChatAnswer(text=_content_to_text(getattr(reply, "content", "")))
    if answer.research is not None:
        result = dict(answer.research)
        result.setdefault("route", "research")
        return result
    return {"route": "chat", "final_response": answer.text, "sources": answer.sources,
            "created_files": files_made_since(owner_id, conversation_id, files_before) if files_before is not None else []}


def _save_failed_turn(store: ChatMemoryStore, request: AgentRequest, request_id: UUID, conversation_id: str, owner_id: str,
                      route: str | None, reason: str, started: float, usage_session: UsageSession | None,
                      files_before: dict | None, partial_text: str = "") -> bool:
    """Keep a run that failed half-way (for example "model overloaded" after several tool calls) in the chat history."""
    try:
        made = files_made_since(owner_id, conversation_id, files_before) if files_before is not None else []
        partial = (partial_text or "").strip()
        if not made and not partial:
            return False
        parts = [partial] if partial else []
        parts.append(f"_The answer could not be finished: {reason.strip().rstrip('.')}._")
        if made:
            shown = ", ".join(made[:8]) + (f" and {len(made) - 8} more" if len(made) > 8 else "")
            parts.append(f"Files saved before it stopped: {shown}. You can find them in this chat's files.")
        parts.append('Send "continue" to pick up where it stopped.')
        response = AgentResponse(
            request_id=request_id, conversation_id=UUID(conversation_id), query=request.query,
            route=route if route in ("chat", "research") else "chat", final_response="\n\n".join(parts), sources=[],
            research_attempts=0, elapsed_ms=int((time.perf_counter() - started) * 1000), attachments=_attachment_infos(request))
        if usage_session is not None:
            _attach_usage_report(response, usage_session)
        _persist_response(store, response, owner_id)
        return True
    except Exception:  # noqa: BLE001 - saving the failure must never hide the real error
        logger.exception("Could not save the failed turn (request_id=%s)", request_id)
        return False


async def _execute_agent_with_session(request: AgentRequest, owner_id: str, usage_session: UsageSession) -> AgentResponse:
    request_id = uuid4()
    started = time.perf_counter()
    store = get_chat_store()
    try:
        conversation_id = await run_in_threadpool(
            store.ensure_conversation,
            owner_id,
            str(request.conversation_id) if request.conversation_id else None,
        )
    except ConversationNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found.") from exc

    requested_formats = detect_export_formats(request.query)
    if requested_formats and is_format_only_request(request.query) and not request.attachments:
        previous = await run_in_threadpool(_find_previous_report, store, owner_id, conversation_id)
        if previous:
            response = AgentResponse(
                request_id=request_id,
                conversation_id=UUID(conversation_id),
                query=request.query,
                route="chat",
                final_response=_conversion_confirmation(requested_formats),
                sources=previous["sources"],
                requested_exports=requested_formats,
                export_title=previous["title"],
                export_markdown=previous["markdown"],
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            )
            _attach_usage_report(response, usage_session)
            await run_in_threadpool(_persist_response, store, response, owner_id)
            await run_in_threadpool(_record_requested_files, owner_id, response)
            schedule_summary_refresh(store, conversation_id)
            return response

    # Exporting an existing response should work even if provider keys have since been removed.
    set_request_keys(await run_in_threadpool(resolve_request_keys, owner_id))
    context = await prepare_conversation_context(store, conversation_id)
    context = with_memory(context, await _load_user_memories(owner_id))
    context = with_project(context, await run_in_threadpool(load_project_context, owner_id, conversation_id))
    slot_claimed = request.research_mode == "deep"
    if slot_claimed:
        _claim_deep_research(owner_id)
    failure_files_before = await run_in_threadpool(workspace_snapshot, owner_id, conversation_id)
    try:
        # One agent loop for every request (chat, tools, research); there is no router LLM.
        result = await run_in_threadpool(
            _run_main_agent_once, request, owner_id, conversation_id, context, request_id, slot_claimed)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        response = _response_from_result(request_id, conversation_id, request.query, result, elapsed_ms)
        response.attachments = _attachment_infos(request)
        _attach_usage_report(response, usage_session)
        await run_in_threadpool(_persist_response, store, response, owner_id)
        if response.requested_exports:
            await run_in_threadpool(_record_requested_files, owner_id, response)
        schedule_memory_update(owner_id, request.query)
        return response
    except HTTPException:
        raise
    except ValueError as exc:
        if str(exc) == "The agent finished without a usable final response.":
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail={
                    "message": str(exc),
                    "request_id": str(request_id),
                },
            ) from exc
        logger.exception("Agent execution failed (request_id=%s)", request_id)
        await run_in_threadpool(_save_failed_turn, store, request, request_id, conversation_id, owner_id, "chat",
                                "the agent stopped because of an internal error", started, usage_session, failure_files_before)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "message": "Agent execution failed. Check the API server console logs for details.",
                "request_id": str(request_id),
            },
        ) from exc
    except Exception as exc:
        from app.core.llm_errors import describe_llm_error
        info = describe_llm_error(exc)
        if info.known:
            logger.warning("Agent request failed (request_id=%s, kind=%s): %s", request_id, info.kind, info.log_line)
        else:
            logger.exception("Agent execution failed (request_id=%s)", request_id)
        await run_in_threadpool(_save_failed_turn, store, request, request_id, conversation_id, owner_id, "chat",
                                info.message, started, usage_session, failure_files_before)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "message": info.message,
                "request_id": str(request_id),
            },
        ) from exc


async def _bind_connectors(owner_id: str, *, interactive: bool = False):
    """Make this user's own MCP connectors (if any) available to this request only."""
    session = await run_in_threadpool(connector_service.load_session, owner_id)
    if session is not None and interactive:
        session.gate = ApprovalGate(owner_id)
    return begin_connectors(session)


async def execute_agent(request: AgentRequest, owner_id: str) -> AgentResponse:
    session = UsageSession()
    token = begin_usage_session(session)
    connectors_token = await _bind_connectors(owner_id)
    try:
        return await _execute_agent_with_session(request, owner_id, session)
    finally:
        end_connectors(connectors_token)
        end_usage_session(token)


def _sse(event: str, data: dict[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False, default=str, separators=(",", ":"))
    return f"event: {event}\ndata: {payload}\n\n"


async def _emit_text(text: str) -> AsyncIterator[str]:
    chunk_size = 90
    for position in range(0, len(text), chunk_size):
        yield _sse("token", {"text": text[position:position + chunk_size]})


def _queued_event(item: dict[str, Any]) -> str:
    """A queued item is either an activity card or a piece of the answer text."""
    if "_token" in item:
        return _sse("token", {"text": item["_token"]})
    return _sse("activity", item)


def _queued_frames(item: dict[str, Any]) -> list[str]:
    """One SSE frame per event. When the model itself hands the task to research, the UI is first switched to research view."""
    if item.get("id") == "research-delegation":
        return [_sse("route", {"route": "research"}), _sse("activity", item)]
    return [_queued_event(item)]


async def _relay_progress(task: "asyncio.Future", queue: "asyncio.Queue[dict[str, Any]]") -> AsyncIterator[str]:
    """Yield live activity events (and heartbeats while idle) until the background task has finished."""
    while True:
        while not queue.empty():
            for frame in _queued_frames(queue.get_nowait()):
                yield frame
        if task.done():
            break
        pending_event = asyncio.create_task(queue.get())
        done_tasks, _ = await asyncio.wait(
            {task, pending_event}, timeout=STREAM_HEARTBEAT_INTERVAL_SECONDS, return_when=asyncio.FIRST_COMPLETED,
        )
        if pending_event in done_tasks:
            for frame in _queued_frames(pending_event.result()):
                yield frame
        else:
            pending_event.cancel()
            try:
                await pending_event
            except asyncio.CancelledError:
                pass
            if task not in done_tasks and not task.done():
                yield _sse("heartbeat", {"timestamp": time.time()})
    await asyncio.sleep(0)
    while not queue.empty():
        for frame in _queued_frames(queue.get_nowait()):
            yield frame


async def _iterate_with_heartbeats(stream, interval: float = STREAM_HEARTBEAT_INTERVAL_SECONDS):
    """Yield async-stream chunks, using None as a heartbeat when no chunk arrives in time."""
    iterator = stream.__aiter__()
    next_chunk = asyncio.create_task(iterator.__anext__())
    try:
        while True:
            done, _ = await asyncio.wait({next_chunk}, timeout=interval)
            if not done:
                yield None
                continue
            try:
                chunk = next_chunk.result()
            except StopAsyncIteration:
                return
            yield chunk
            next_chunk = asyncio.create_task(iterator.__anext__())
    finally:
        if not next_chunk.done():
            next_chunk.cancel()
            try:
                await next_chunk
            except asyncio.CancelledError:
                pass
        close = getattr(iterator, "aclose", None)
        if callable(close):
            await close()


def _research_runner(
    request: AgentRequest,
    context: str,
    *,
    request_id: UUID,
    owner_id: str,
    conversation_id: str,
    publish_progress: Any,
    streaming: bool,
    slot_claimed: bool = False,
):
    """The Deep Research pipeline as a function the main agent loop can call: task -> result dict."""
    from langchain_core.runnables import RunnableLambda

    def runner(task: str) -> dict[str, Any]:
        if not slot_claimed:
            try:
                _claim_deep_research(owner_id)
            except HTTPException as exc:
                raise ResearchUnavailable(str(exc.detail)) from exc
        config = run_config(
            request_id=request_id, owner_id=owner_id, conversation_id=conversation_id,
            streaming=streaming, route="research",
            base={"recursion_limit": GRAPH_RECURSION_LIMIT, "configurable": {"progress_callback": publish_progress}},
        )
        research_query = (task.strip() or request.query) + export_hint(detect_export_formats(request.query))
        return RunnableLambda(
            lambda _, config=None: run_research_task(
                topic=request.query, research_query=research_query,
                conversation_context=context, config=config,
            ),
            name="research_agent.research",
        ).invoke({}, config)

    return runner


async def _stream_agent_events(
    request: AgentRequest,
    owner_id: str,
    conversation_id: str,
    usage_session: UsageSession,
) -> AsyncIterator[str]:
    request_id = uuid4()
    started = time.perf_counter()
    store = get_chat_store()
    accumulated_text = ""
    route: str | None = None
    graph_task: asyncio.Task | None = None
    cancel_event = threading.Event()
    failure_files_before = await run_in_threadpool(workspace_snapshot, owner_id, conversation_id)
    try:
        requested_formats = detect_export_formats(request.query)
        if requested_formats and is_format_only_request(request.query) and not request.attachments:
            previous = await run_in_threadpool(_find_previous_report, store, owner_id, conversation_id)
            if previous:
                yield _sse("meta", {"request_id": str(request_id), "conversation_id": conversation_id})
                route = "chat"
                yield _sse("route", {"route": route})
                confirmation = _conversion_confirmation(requested_formats)
                accumulated_text = confirmation
                async for event in _emit_text(confirmation):
                    yield event
                response = AgentResponse(
                    request_id=request_id,
                    conversation_id=UUID(conversation_id),
                    query=request.query,
                    route="chat",
                    final_response=confirmation,
                    sources=previous["sources"],
                    requested_exports=requested_formats,
                    export_title=previous["title"],
                    export_markdown=previous["markdown"],
                    elapsed_ms=int((time.perf_counter() - started) * 1000),
                )
                _attach_usage_report(response, usage_session)
                await run_in_threadpool(_persist_response, store, response, owner_id)
                await run_in_threadpool(_record_requested_files, owner_id, response)
                schedule_summary_refresh(store, conversation_id)
                yield _sse("done", response.model_dump(mode="json"))
                return
            # No reusable report exists; this is a new request despite its format wording.
            set_request_keys(await run_in_threadpool(resolve_request_keys, owner_id))

        from langchain_core.messages import HumanMessage, SystemMessage

        yield _sse("meta", {"request_id": str(request_id), "conversation_id": conversation_id})
        context = await prepare_conversation_context(store, conversation_id, summarize=False)
        context = with_memory(context, await _load_user_memories(owner_id))
        context = with_project(context, await run_in_threadpool(load_project_context, owner_id, conversation_id))
        casual = is_casual_chat(request.query) and not request.attachments   # a message with files is never small talk
        if casual:
            # Greetings and small talk: no router LLM call, no workflow panel.
            route = "chat"
            yield _sse("route", {"route": route})
        else:
            # No router call: the Research switch runs the research workflow, anything else goes to the chat assistant,
            # which decides by itself whether to search the web or use the user's tools.
            route = "research" if request.research_mode == "deep" else "chat"
            yield _sse("route", {"route": route})

        if route == "chat":
            from app.llm.gemini import light_llm, think_llm

            # Think is available even when there are no tools to call. Deep research is routed
            # below and enables its own higher-effort lead/researcher model.
            chat_llm = think_llm if request.think else light_llm

            chat_config = run_config(
                request_id=request_id, owner_id=owner_id, conversation_id=conversation_id,
                streaming=True, route="chat", run_name="research_agent.chat",
            )
            tool_session = None if casual else current_connectors()
            chat_message = _context_message(context, request.query + export_hint(detect_export_formats(request.query), code_tools=not casual and sandbox_tools_available()))
            chat_sources: list[dict[str, str]] = []
            created_files: list[str] = []
            chat_research: dict[str, Any] | None = None
            tool_log = ToolCardLog()
            if not casual and (tools_available(tool_session) or workspace_tools_enabled()):
                # One assistant loop: it may search the web or use the user's connected tools (writes need approval).
                yield _sse("status", {"message": "Thinking it through…" if request.think else "Working on it…"})
                progress_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
                loop = asyncio.get_running_loop()

                def publish_chat_progress(event: dict[str, Any]) -> None:
                    if cancel_event.is_set():
                        raise RunCancelled()  # unwinds the loop (and any approval wait) after Stop
                    tool_log.add(event)       # kept so the cards can be saved with the answer
                    loop.call_soon_threadsafe(progress_queue.put_nowait, event)

                def publish_chat_token(text: str) -> None:
                    if cancel_event.is_set():
                        raise RunCancelled()
                    loop.call_soon_threadsafe(progress_queue.put_nowait, {"_token": text})

                await run_in_threadpool(save_uploads, owner_id, conversation_id, request.prepared_attachments())
                files_before = await run_in_threadpool(workspace_snapshot, owner_id, conversation_id)
                loop_config = {"configurable": {"progress_callback": publish_chat_progress}}
                graph_task = asyncio.create_task(run_in_threadpool(
                    run_chat_agent, tool_session, chat_message,
                    loop_config,
                    think=request.think, on_token=publish_chat_token,
                    select_query=request.query, attachments=request.prepared_attachments(),
                    extra_tools=chat_extra_tools(owner_id, conversation_id, loop_config),
                    research_runner=_research_runner(
                        request, context, request_id=request_id, owner_id=owner_id, conversation_id=conversation_id,
                        publish_progress=publish_chat_progress, streaming=True, slot_claimed=False),
                    allow_auto_research=AGENT_AUTO_RESEARCH,
                ))
                graph_task.add_done_callback(lambda task: task.cancelled() or task.exception())
                async for event in _relay_progress(graph_task, progress_queue):
                    yield event
                answer = await graph_task
                created_files = await run_in_threadpool(files_made_since, owner_id, conversation_id, files_before)
                accumulated_text = answer.text
                chat_sources = answer.sources
                chat_research = answer.research
            else:
                with usage_step("writer"):
                    async for chunk in _iterate_with_heartbeats(
                        chat_llm.astream(
                            [
                                SystemMessage(content=CHAT_RESPONSE_PROMPT),
                                build_user_message(chat_message, request.prepared_attachments()),
                            ],
                            config=chat_config,
                        ),
                        interval=STREAM_HEARTBEAT_INTERVAL_SECONDS,
                    ):
                        if chunk is None:
                            yield _sse("heartbeat", {"timestamp": time.time()})
                            continue
                        text = _content_to_text(getattr(chunk, "content", ""))
                        if text:
                            accumulated_text += text
                            yield _sse("token", {"text": text})
            if chat_research is not None:
                # The main agent delegated to the research workflow: its verified report is the answer, delivered as-is.
                route = "research"
                chat_research.setdefault("route", "research")
                response = _response_from_result(
                    request_id, conversation_id, request.query, chat_research, int((time.perf_counter() - started) * 1000))
                accumulated_text = response.final_response
                async for event in _emit_text(accumulated_text):
                    yield event
            else:
                if not accumulated_text.strip():
                    raise RuntimeError("The chat model returned an empty response.")
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                response = AgentResponse(
                    request_id=request_id,
                    conversation_id=UUID(conversation_id),
                    query=request.query,
                    route="chat",
                    final_response=accumulated_text.strip(),
                    sources=chat_sources,
                    tool_calls=tool_log.cards(),
                    research_attempts=0,
                    requested_exports=(exports := remaining_export_formats(detect_export_formats(request.query), created_files)),
                    export_title=infer_export_title(request.query, accumulated_text) if exports else None,
                    elapsed_ms=elapsed_ms,
                )
        else:
            _claim_deep_research(owner_id)  # only real research runs are counted (switch on, or the router chose research)
            yield _sse("status", {"message": "Starting Deep Agent: planning and parallel research, then verified report writing…"})
            # One agent loop: research is a tool call of the main agent, already decided by the Deep Research switch.
            progress_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
            loop = asyncio.get_running_loop()

            def publish_progress(event: dict[str, Any]) -> None:
                if cancel_event.is_set():
                    raise RunCancelled()  # called from worker threads: unwinds the research after the user pressed Stop
                loop.call_soon_threadsafe(progress_queue.put_nowait, event)

            graph_task = asyncio.create_task(run_in_threadpool(
                run_chat_agent, None, request.query, {"configurable": {"progress_callback": publish_progress}},
                research_runner=_research_runner(
                    request, context, request_id=request_id, owner_id=owner_id, conversation_id=conversation_id,
                    publish_progress=publish_progress, streaming=True, slot_claimed=True),
                force_research=True,
            ))
            graph_task.add_done_callback(lambda task: task.cancelled() or task.exception())
            async for event in _relay_progress(graph_task, progress_queue):
                yield event
            result = (await graph_task).research or {}
            result.setdefault("route", "research")
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            response = _response_from_result(request_id, conversation_id, request.query, result, elapsed_ms)
            accumulated_text = response.final_response
            async for event in _emit_text(accumulated_text):
                yield event

        response.attachments = _attachment_infos(request)
        _attach_usage_report(response, usage_session)
        await run_in_threadpool(_persist_response, store, response, owner_id)
        if response.requested_exports:
            await run_in_threadpool(_record_requested_files, owner_id, response)
        schedule_summary_refresh(store, conversation_id)
        schedule_memory_update(owner_id, request.query)
        yield _sse("done", response.model_dump(mode="json"))
    except (asyncio.CancelledError, GeneratorExit):
        # The browser aborted the stream (Stop button, closed tab). Stop the work and keep what exists.
        cancel_event.set()
        for pending in (graph_task,):
            if pending is not None and not pending.done():
                pending.cancel()
        try:
            partial = accumulated_text.strip()
            note = "_Response stopped._" if route != "research" else "_Research stopped before the report was finished._"
            stopped_response = AgentResponse(
                request_id=request_id,
                conversation_id=UUID(conversation_id),
                query=request.query,
                route=route if route in ("chat", "research") else "chat",
                final_response=f"{partial}\n\n{note}" if partial else note,
                sources=[],
                research_attempts=0,
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                attachments=_attachment_infos(request),
            )
            _attach_usage_report(stopped_response, usage_session)
            _persist_response(store, stopped_response, owner_id)
        except Exception:
            logger.exception("Could not save the stopped turn (request_id=%s)", request_id)
        raise
    except Exception as exc:
        from app.core.llm_errors import describe_llm_error
        info = describe_llm_error(exc)
        if info.known:
            logger.warning("Request failed (request_id=%s, kind=%s): %s", request_id, info.kind, info.log_line)
        else:
            logger.exception("Streaming agent execution failed (request_id=%s)", request_id)
        await run_in_threadpool(_save_failed_turn, store, request, request_id, conversation_id, owner_id, route,
                                info.message, started, usage_session, failure_files_before, accumulated_text)
        yield _sse("error", {
            "request_id": str(request_id),
            "kind": info.kind,
            "message": info.message,
        })

async def stream_agent_events(
    request: AgentRequest,
    owner_id: str,
    conversation_id: str,
) -> AsyncIterator[str]:
    """Wrap the SSE workflow in a request-local usage context."""
    session = UsageSession()
    token = begin_usage_session(session)
    connectors_token = await _bind_connectors(owner_id, interactive=True)
    try:
        async for event in _stream_agent_events(request, owner_id, conversation_id, session):
            yield event
    finally:
        end_connectors(connectors_token)
        end_usage_session(token)
