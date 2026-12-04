"""Projects, step 3: the page, the script and the one new endpoint behind the chat's project menu.

The behaviour of projects.js (create, edit, files, move a chat, sign-out) was also run in a browser-like DOM against the real
API; these tests keep the pieces from drifting apart without needing a browser."""
import re
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import app.main as api
from tests.test_projects import env  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parent.parent
HTML = (ROOT / "app" / "templates" / "index.html").read_text(encoding="utf-8")
APP_JS = (ROOT / "app" / "static" / "js" / "app.js").read_text(encoding="utf-8")
PROJECTS_JS = (ROOT / "app" / "static" / "js" / "projects.js").read_text(encoding="utf-8")


def test_every_element_the_script_looks_for_exists_in_the_page():
    ids = set(re.findall(r'\$\("#([\w-]+)"\)', PROJECTS_JS))
    assert len(ids) >= 20
    missing = sorted(i for i in ids if f'id="{i}"' not in HTML)
    assert missing == []


def test_the_script_never_builds_html_from_text():
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert banned not in PROJECTS_JS


def test_page_loads_the_script_after_app_js_and_has_the_dialog_and_menu():
    assert HTML.index("js/app.js") < HTML.index("js/projects.js")
    assert 'id="projects-dialog"' in HTML and 'id="projects-button"' in HTML and 'id="chat-project-select"' in HTML


def test_app_js_tells_the_script_when_the_chat_changes_and_exposes_what_the_script_uses():
    assert APP_JS.count("window.ProjectsUI?.onConversationChanged(") == 3      # a chat is loaded, a new chat starts, a new chat is created
    assert "window.ProjectsUI?.reset()" in APP_JS                               # sign-out
    bridge = APP_JS[APP_JS.index("window.AppBridge = Object.freeze({"):]
    used = set(re.findall(r"bridge\(\)\.(\w+)", PROJECTS_JS))
    assert used and all(re.search(rf"\b{name}\b", bridge) for name in used), used


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("script", ["projects.js", "app.js"])
def test_scripts_have_valid_syntax(script):
    result = subprocess.run(["node", "--check", str(ROOT / "app" / "static" / "js" / script)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_the_page_renders_with_the_new_script():
    page = TestClient(api.app).get("/ui")
    assert page.status_code == 200 and "js/projects.js" in page.text and "projects-dialog" in page.text


# ── GET /api/v1/conversations/{id}/project ──────────────────────────────────────────────────────────────────────
def test_conversation_project_endpoint(env):  # noqa: F811
    c = env.client_for(env.alice)
    loose = c.post("/api/v1/conversations").json()["conversation_id"]
    assert c.get(f"/api/v1/conversations/{loose}/project").json() == {"conversation_id": loose, "project_id": None}
    pid = c.post("/api/v1/projects", json={"name": "P"}).json()["project_id"]
    c.put(f"/api/v1/conversations/{loose}/project", json={"project_id": pid})
    assert c.get(f"/api/v1/conversations/{loose}/project").json()["project_id"] == pid


def test_conversation_project_endpoint_is_private(env):  # noqa: F811
    me = env.client_for(env.alice)
    mine = me.post("/api/v1/conversations").json()["conversation_id"]
    stranger = env.client_for(env.bob)
    assert stranger.get(f"/api/v1/conversations/{mine}/project").status_code == 404
    assert TestClient(api.app).get(f"/api/v1/conversations/{mine}/project").status_code == 401
    assert me.get("/api/v1/conversations/not-a-uuid/project").status_code == 422
    assert me.get(f"/api/v1/conversations/{uuid4()}/project").status_code == 404


# ── the project tag in the sidebar chat list ────────────────────────────────────────────────────────────────────
def test_project_chats_endpoint_lists_only_my_tagged_chats(env):  # noqa: F811
    me, stranger = env.client_for(env.alice), env.client_for(env.bob)
    tagged = me.post("/api/v1/conversations").json()["conversation_id"]
    loose = me.post("/api/v1/conversations").json()["conversation_id"]
    pid = me.post("/api/v1/projects", json={"name": "Hinglish test"}).json()["project_id"]
    me.put(f"/api/v1/conversations/{tagged}/project", json={"project_id": pid})
    assert me.get("/api/v1/project-chats").json() == {"chats": {tagged: {"project_id": pid, "name": "Hinglish test"}}}
    assert loose not in me.get("/api/v1/project-chats").json()["chats"]
    assert stranger.get("/api/v1/project-chats").json() == {"chats": {}}
    assert TestClient(api.app).get("/api/v1/project-chats").status_code == 401
    me.patch(f"/api/v1/projects/{pid}", json={"name": "Renamed"})
    assert me.get("/api/v1/project-chats").json()["chats"][tagged]["name"] == "Renamed"
    me.delete(f"/api/v1/projects/{pid}")
    assert me.get("/api/v1/project-chats").json() == {"chats": {}}


def test_project_chats_endpoint_never_breaks_when_projects_are_unavailable(env, monkeypatch):  # noqa: F811
    me = env.client_for(env.alice)

    class Broken:
        def chat_project_map(self, owner_id):
            raise RuntimeError("column conversations.project_id does not exist")

    monkeypatch.setattr("app.api.project_routes.get_project_store", lambda: Broken())
    response = me.get("/api/v1/project-chats")
    assert response.status_code == 200 and response.json() == {"chats": {}}


def test_sidebar_tag_is_wired_and_written_with_textcontent():
    assert "window.ProjectsUI?.tagChats()" in APP_JS
    assert "tagChats" in PROJECTS_JS and 'tag.textContent = info.name' in PROJECTS_JS
    assert ".history-project" in (ROOT / "app" / "static" / "css" / "app.css").read_text(encoding="utf-8")


# ── preview and download of a project's files ───────────────────────────────────────────────────────────────────
WORKSPACE_JS = (ROOT / "app" / "static" / "js" / "workspace.js").read_text(encoding="utf-8")


def test_project_files_open_in_the_shared_preview_dialog_read_only():
    assert "openProjectFile" in WORKSPACE_JS and "window.WorkspaceFiles = Object.freeze({ refresh, openProjectFile })" in WORKSPACE_JS
    assert "/api/v1/projects/" in WORKSPACE_JS and "${base}/content${query}" in WORKSPACE_JS and "${base}/download${query}" in WORKSPACE_JS and "canDelete: false" in WORKSPACE_JS
    assert "dialogDelete.hidden = !source.canDelete" in WORKSPACE_JS
    assert "window.WorkspaceFiles?.openProjectFile(projectId, file)" in PROJECTS_JS
    assert "innerHTML = " not in PROJECTS_JS and "srcdoc" in WORKSPACE_JS and 'setAttribute("sandbox", "allow-scripts")' in WORKSPACE_JS


def test_project_file_preview_and_download_routes_are_owner_checked_and_safe(env):  # noqa: F811
    me, stranger = env.client_for(env.alice), env.client_for(env.bob)
    pid = me.post("/api/v1/projects", json={"name": "Docs"}).json()["project_id"]
    import base64
    data = base64.b64encode(b"favourite number 4821").decode()
    assert me.post(f"/api/v1/projects/{pid}/files", json={"name": "notes.md", "mime_type": "text/markdown", "data": data}).status_code == 201
    content = me.get(f"/api/v1/projects/{pid}/files/content", params={"path": "notes.md"}).json()
    assert content["is_text"] and content["content"] == "favourite number 4821"
    download = me.get(f"/api/v1/projects/{pid}/files/download", params={"path": "notes.md"})
    assert download.content == b"favourite number 4821"
    assert download.headers["content-disposition"].startswith("attachment") and download.headers["x-content-type-options"] == "nosniff"
    for path in ("content", "download"):
        assert stranger.get(f"/api/v1/projects/{pid}/files/{path}", params={"path": "notes.md"}).status_code == 404
        assert me.get(f"/api/v1/projects/{pid}/files/{path}", params={"path": "../secret"}).status_code in (400, 404)
