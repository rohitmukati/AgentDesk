"""HTTP routes for projects: create / list / edit / delete, chats inside a project, and the project's files."""
from __future__ import annotations

import logging
import mimetypes
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.api import routes as api_routes
from app.api.schemas import AttachmentIn, ConversationListItem, CreateConversationResponse
from app.core.attachments import safe_name
from app.services import projects as project_service
from app.services.chat_memory import ConversationNotFoundError
from app.services.projects import ProjectError, ProjectNotFoundError, get_project_store
from app.services.workspace import MAX_READ_CHARS, Workspace, WorkspaceError

logger = logging.getLogger("research_agent.project_routes")

router = APIRouter(tags=["projects"])


class CreateProjectRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=project_service.NAME_MAX)
    instructions: str = Field(default="", max_length=project_service.INSTRUCTIONS_MAX)


class UpdateProjectRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str | None = Field(default=None, min_length=1, max_length=project_service.NAME_MAX)
    instructions: str | None = Field(default=None, max_length=project_service.INSTRUCTIONS_MAX)


class ProjectOut(BaseModel):
    project_id: UUID
    name: str
    instructions: str
    created_at: str
    updated_at: str


class MoveConversationRequest(BaseModel):
    project_id: UUID | None = None      # null takes the chat out of its project


class ProjectFile(BaseModel):
    path: str
    size: int
    modified: float


class ProjectFileContent(BaseModel):
    path: str
    size: int
    is_text: bool
    content: str = ""
    truncated: bool = False


def _store():
    return get_project_store()


async def _call(func, *args):
    """Run a store call in a thread and turn the store's errors into the right HTTP status."""
    try:
        return await run_in_threadpool(func, *args)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc
    except ConversationNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found.") from exc
    except ProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


async def _project(project_id: UUID, owner_id: str) -> dict:
    return await _call(_store().get_project, owner_id, str(project_id))


async def _files(project_id: UUID, owner_id: str) -> Workspace:
    await _project(project_id, owner_id)        # proves the project is this user's before any file is touched
    try:
        return project_service.project_workspace(owner_id, str(project_id))
    except (ProjectNotFoundError, WorkspaceError) as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc


def _existing(ws: Workspace, path: str) -> None:
    try:
        found = ws.exists(path)
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not found:
        raise HTTPException(status_code=404, detail="File not found.")


# ── projects ────────────────────────────────────────────────────────────────────────────────────────────────────
@router.post("/api/v1/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def create_project(body: CreateProjectRequest, owner_id: str = Depends(api_routes.require_authenticated_user)):
    return ProjectOut.model_validate(await _call(_store().create_project, owner_id, body.name, body.instructions))


@router.get("/api/v1/projects", response_model=list[ProjectOut])
async def list_projects(owner_id: str = Depends(api_routes.require_authenticated_user)):
    return [ProjectOut.model_validate(p) for p in await _call(_store().list_projects, owner_id)]


@router.get("/api/v1/projects/{project_id}", response_model=ProjectOut)
async def get_project(project_id: UUID, owner_id: str = Depends(api_routes.require_authenticated_user)):
    return ProjectOut.model_validate(await _project(project_id, owner_id))


@router.patch("/api/v1/projects/{project_id}", response_model=ProjectOut)
async def update_project(project_id: UUID, body: UpdateProjectRequest,
                         owner_id: str = Depends(api_routes.require_authenticated_user)):
    result = await _call(_store().update_project, owner_id, str(project_id), body.name, body.instructions)
    return ProjectOut.model_validate(result)


@router.delete("/api/v1/projects/{project_id}")
async def delete_project(project_id: UUID, owner_id: str = Depends(api_routes.require_authenticated_user)):
    if not await _call(_store().delete_project, owner_id, str(project_id)):
        raise HTTPException(status_code=404, detail="Project not found.")
    try:    # the project's files go with it; a cleanup problem must never fail the delete
        await run_in_threadpool(project_service.project_workspace(owner_id, str(project_id)).delete_all)
    except Exception:
        import logging
        logging.getLogger("research_agent.projects").warning("Could not remove the files of a deleted project", exc_info=True)
    return {"deleted": True, "project_id": str(project_id)}


# ── chats in a project ──────────────────────────────────────────────────────────────────────────────────────────
@router.post("/api/v1/projects/{project_id}/conversations", response_model=CreateConversationResponse,
             status_code=status.HTTP_201_CREATED)
async def create_project_conversation(project_id: UUID, owner_id: str = Depends(api_routes.require_authenticated_user)):
    await _project(project_id, owner_id)
    chats = api_routes.get_chat_store()
    created = await run_in_threadpool(chats.create_conversation, owner_id)
    try:
        await _call(_store().set_conversation_project, owner_id, str(created["conversation_id"]), str(project_id))
    except HTTPException:
        await run_in_threadpool(chats.delete_conversation, owner_id, str(created["conversation_id"]))
        raise
    return CreateConversationResponse.model_validate(created)


@router.get("/api/v1/projects/{project_id}/conversations", response_model=list[ConversationListItem])
async def list_project_conversations(project_id: UUID, owner_id: str = Depends(api_routes.require_authenticated_user)):
    rows = await _call(_store().list_project_conversations, owner_id, str(project_id))
    return [ConversationListItem.model_validate(r) for r in rows]


@router.get("/api/v1/project-chats")
async def project_chats(owner_id: str = Depends(api_routes.require_authenticated_user)):
    """Which of the signed-in user's chats are in a project, for the small project tag in the sidebar chat list."""
    try:
        chat_map = await run_in_threadpool(_store().chat_project_map, owner_id)
        names = {p["project_id"]: p["name"] for p in await run_in_threadpool(_store().list_projects, owner_id)} if chat_map else {}
    except Exception:  # noqa: BLE001 - a missing table/column must not break the chat list
        logger.warning("project tags unavailable (has docs/projects_schema.sql been run?)", exc_info=True)
        return {"chats": {}}
    return {"chats": {chat: {"project_id": pid, "name": names[pid]} for chat, pid in chat_map.items() if pid in names}}


@router.get("/api/v1/conversations/{conversation_id}/project")
async def conversation_project(conversation_id: UUID, owner_id: str = Depends(api_routes.require_authenticated_user)):
    """Which project (if any) a chat belongs to. The chat page uses it to show the project of the open chat."""
    project_id = await _call(_store().get_conversation_project_id, owner_id, str(conversation_id))
    return {"conversation_id": str(conversation_id), "project_id": project_id}


@router.put("/api/v1/conversations/{conversation_id}/project")
async def move_conversation(conversation_id: UUID, body: MoveConversationRequest,
                            owner_id: str = Depends(api_routes.require_authenticated_user)):
    await _call(_store().set_conversation_project, owner_id, str(conversation_id),
                str(body.project_id) if body.project_id else None)
    return {"conversation_id": str(conversation_id), "project_id": str(body.project_id) if body.project_id else None}


# ── project files ───────────────────────────────────────────────────────────────────────────────────────────────
@router.get("/api/v1/projects/{project_id}/files", response_model=list[ProjectFile])
async def list_project_files(project_id: UUID, owner_id: str = Depends(api_routes.require_authenticated_user)):
    ws = await _files(project_id, owner_id)
    return [ProjectFile(**item.as_dict()) for item in await run_in_threadpool(ws.list)]


@router.post("/api/v1/projects/{project_id}/files", response_model=ProjectFile, status_code=status.HTTP_201_CREATED)
async def add_project_file(project_id: UUID, body: AttachmentIn,
                           owner_id: str = Depends(api_routes.require_authenticated_user)):
    """Add one image, PDF or text file (base64 in JSON, the same format as a chat attachment)."""
    ws = await _files(project_id, owner_id)
    info = await _call(project_service.add_project_file, ws, body.prepared)
    return ProjectFile(**info.as_dict())


@router.get("/api/v1/projects/{project_id}/files/content", response_model=ProjectFileContent)
async def read_project_file(project_id: UUID, path: str = Query(min_length=1, max_length=300),
                            owner_id: str = Depends(api_routes.require_authenticated_user)):
    ws = await _files(project_id, owner_id)
    _existing(ws, path)
    try:
        size = len(await run_in_threadpool(ws.read_bytes, path))
        text, truncated = await run_in_threadpool(ws.read_text, path, MAX_READ_CHARS)
    except WorkspaceError as exc:
        if "binary" in str(exc):
            return ProjectFileContent(path=path, size=size, is_text=False)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ProjectFileContent(path=path, size=size, is_text=True, content=text, truncated=truncated)


@router.get("/api/v1/projects/{project_id}/files/download")
async def download_project_file(project_id: UUID, path: str = Query(min_length=1, max_length=300),
                                owner_id: str = Depends(api_routes.require_authenticated_user)) -> Response:
    ws = await _files(project_id, owner_id)
    _existing(ws, path)
    try:
        data = await run_in_threadpool(ws.read_bytes, path)
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    name = safe_name(path)
    return Response(content=data, media_type=mimetypes.guess_type(name)[0] or "application/octet-stream", headers={
        "Content-Disposition": f'attachment; filename="{name}"',
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    })


@router.delete("/api/v1/projects/{project_id}/files")
async def delete_project_file(project_id: UUID, path: str = Query(min_length=1, max_length=300),
                              owner_id: str = Depends(api_routes.require_authenticated_user)):
    ws = await _files(project_id, owner_id)
    try:
        deleted = await run_in_threadpool(ws.delete, path)
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="File not found.")
    return {"deleted": True}
