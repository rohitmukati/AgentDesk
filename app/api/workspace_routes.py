"""HTTP access to the files an agent made in a conversation's workspace (list, read for preview, download, delete)."""
from __future__ import annotations

import mimetypes
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.api import routes as api_routes
from app.core.attachments import safe_name
from app.services.chat_memory import ConversationNotFoundError
from app.services.workspace import MAX_READ_CHARS, Workspace, WorkspaceError, get_workspace

router = APIRouter(tags=["workspace"])


class WorkspaceFile(BaseModel):
    path: str
    size: int
    modified: float


class WorkspaceFileContent(BaseModel):
    path: str
    size: int
    is_text: bool
    content: str = ""
    truncated: bool = False


async def _workspace(conversation_id: UUID, owner_id: str) -> Workspace:
    try:
        await run_in_threadpool(api_routes.get_chat_store().get_conversation, owner_id, str(conversation_id))
    except ConversationNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found.") from exc
    try:
        return get_workspace(owner_id, str(conversation_id))
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _existing(ws: Workspace, path: str) -> None:
    """404 for a file that is not there, 400 for a path that is not allowed."""
    try:
        found = ws.exists(path)
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not found:
        raise HTTPException(status_code=404, detail="File not found.")


@router.get("/api/v1/conversations/{conversation_id}/workspace", response_model=list[WorkspaceFile])
async def list_workspace_files(conversation_id: UUID, owner_id: str = Depends(api_routes.require_authenticated_user)):
    ws = await _workspace(conversation_id, owner_id)
    files = await run_in_threadpool(ws.list)
    return [WorkspaceFile(**item.as_dict()) for item in files]


@router.get("/api/v1/conversations/{conversation_id}/workspace/content", response_model=WorkspaceFileContent)
async def read_workspace_file(
    conversation_id: UUID,
    path: str = Query(min_length=1, max_length=300),
    owner_id: str = Depends(api_routes.require_authenticated_user),
):
    """The text of a file for an in-app preview. Binary files return is_text=false and no content (use download)."""
    ws = await _workspace(conversation_id, owner_id)
    _existing(ws, path)
    try:
        size = len(await run_in_threadpool(ws.read_bytes, path))
        text, truncated = await run_in_threadpool(ws.read_text, path, MAX_READ_CHARS)
    except WorkspaceError as exc:
        if "binary" in str(exc):
            return WorkspaceFileContent(path=path, size=size, is_text=False)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return WorkspaceFileContent(path=path, size=size, is_text=True, content=text, truncated=truncated)


@router.get("/api/v1/conversations/{conversation_id}/workspace/download")
async def download_workspace_file(
    conversation_id: UUID,
    path: str = Query(min_length=1, max_length=300),
    owner_id: str = Depends(api_routes.require_authenticated_user),
) -> Response:
    ws = await _workspace(conversation_id, owner_id)
    _existing(ws, path)
    try:
        data = await run_in_threadpool(ws.read_bytes, path)
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    name = safe_name(path)
    media_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return Response(content=data, media_type=media_type, headers={
        "Content-Disposition": f'attachment; filename="{name}"',
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    })


@router.delete("/api/v1/conversations/{conversation_id}/workspace")
async def delete_workspace_file(
    conversation_id: UUID,
    path: str = Query(min_length=1, max_length=300),
    owner_id: str = Depends(api_routes.require_authenticated_user),
):
    ws = await _workspace(conversation_id, owner_id)
    try:
        deleted = await run_in_threadpool(ws.delete, path)
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="File not found.")
    return {"deleted": True}
