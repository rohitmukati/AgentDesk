import pytest

from app.services.workspace import Workspace, WorkspaceError

OWNER = "user-1"
CONV = "11111111-1111-1111-1111-111111111111"


@pytest.fixture
def ws(tmp_path):
    return Workspace(OWNER, CONV, root=tmp_path)


def test_write_read_list_roundtrip(ws):
    info = ws.write_text("notes/a.md", "hello")
    assert info.path == "notes/a.md" and info.size == 5
    assert ws.read_text("notes/a.md") == ("hello", False)
    assert [f.path for f in ws.list()] == ["notes/a.md"]
    assert ws.exists("notes/a.md")


def test_overwrite_replaces_content_and_keeps_one_file(ws):
    ws.write_text("a.txt", "one")
    ws.write_text("a.txt", "two!")
    assert ws.read_text("a.txt")[0] == "two!"
    assert len(ws.list()) == 1


@pytest.mark.parametrize("bad", ["../x", "a/../../x", "/etc/passwd", "C:/x", "", "   ", ".env", "a/.hidden/b", "a\x00b", "x" * 300])
def test_bad_paths_are_refused(ws, bad):
    with pytest.raises(WorkspaceError):
        ws.write_text(bad, "x")


def test_backslash_traversal_is_refused(ws):
    with pytest.raises(WorkspaceError):
        ws.write_text("..\\x", "x")


def test_symlink_cannot_escape(ws, tmp_path):
    outside = tmp_path / "secret.txt"
    outside.write_text("top secret")
    ws.write_text("ok.txt", "fine")
    (ws.base / "link.txt").symlink_to(outside)
    with pytest.raises(WorkspaceError):
        ws.read_text("link.txt")
    assert [f.path for f in ws.list()] == ["ok.txt"]       # links are not even listed


def test_symlinked_folder_cannot_escape(ws, tmp_path):
    ws.write_text("ok.txt", "fine")
    (ws.base / "dir").symlink_to(tmp_path)
    with pytest.raises(WorkspaceError):
        ws.write_text("dir/new.txt", "x")


def test_owners_and_conversations_are_isolated(tmp_path):
    a = Workspace("alice", CONV, root=tmp_path)
    b = Workspace("bob", CONV, root=tmp_path)
    c = Workspace("alice", "22222222-2222-2222-2222-222222222222", root=tmp_path)
    a.write_text("f.txt", "alice")
    assert b.list() == [] and c.list() == []
    with pytest.raises(WorkspaceError):
        b.read_text("f.txt")


@pytest.mark.parametrize("owner,conv", [("../x", CONV), (OWNER, "a/b"), ("", CONV), (OWNER, "")])
def test_invalid_ids_are_refused(tmp_path, owner, conv):
    with pytest.raises(WorkspaceError):
        Workspace(owner, conv, root=tmp_path)


def test_limits(tmp_path, monkeypatch):
    import app.services.workspace as w
    monkeypatch.setattr(w, "MAX_FILE_BYTES", 10)
    monkeypatch.setattr(w, "MAX_FILES", 2)
    monkeypatch.setattr(w, "MAX_TOTAL_BYTES", 15)
    ws = Workspace(OWNER, CONV, root=tmp_path)
    with pytest.raises(WorkspaceError):
        ws.write_bytes("big.bin", b"x" * 11)
    ws.write_bytes("a", b"x" * 8)
    ws.write_bytes("a", b"x" * 9)          # overwrite is judged by the new size, not added on top
    ws.write_bytes("b", b"x" * 6)
    with pytest.raises(WorkspaceError):    # third file
        ws.write_bytes("c", b"x")
    with pytest.raises(WorkspaceError):    # total would be 9 + 8 = 17 > 15
        ws.write_bytes("b", b"x" * 8)


def test_binary_file_is_not_read_as_text_and_text_is_truncated(ws):
    ws.write_bytes("img.png", b"\x89PNG\x00\x01")
    with pytest.raises(WorkspaceError):
        ws.read_text("img.png")
    ws.write_text("long.txt", "a" * 50)
    text, truncated = ws.read_text("long.txt", max_chars=10)
    assert text == "a" * 10 and truncated is True


def test_missing_file_and_delete(ws):
    with pytest.raises(WorkspaceError):
        ws.read_text("nope.txt")
    ws.write_text("d/e/f.txt", "x")
    assert ws.delete("d/e/f.txt") is True
    assert ws.delete("d/e/f.txt") is False
    assert not (ws.base / "d").exists()    # empty folders are cleaned up
    ws.write_text("g.txt", "x")
    ws.delete_all()
    assert ws.list() == []


def test_no_temp_files_are_left_behind(ws):
    ws.write_text("a.txt", "x")
    assert [p.name for p in ws.base.iterdir()] == ["a.txt"]


# ── safety against a program that ran in the sandbox ────────────────────────

def test_list_never_goes_through_a_link(ws, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("s")
    ws.write_text("ok.txt", "fine")
    (ws.base / "dirlink").symlink_to(outside)
    (ws.base / "filelink").symlink_to(outside / "secret.txt")
    assert [f.path for f in ws.list()] == ["ok.txt"]


def test_hidden_files_are_not_listed(ws):
    ws.write_text("ok.txt", "x")
    (ws.base / ".cache").mkdir()
    (ws.base / ".cache" / "junk").write_text("x")
    (ws.base / ".hidden").write_text("x")
    assert [f.path for f in ws.list()] == ["ok.txt"]


def test_sanitize_removes_links_special_hidden_and_oversized_files(ws, tmp_path, monkeypatch):
    import os
    import app.services.workspace as w
    monkeypatch.setattr(w, "MAX_FILE_BYTES", 100)
    ws.write_text("ok.txt", "fine")
    ws.base.mkdir(parents=True, exist_ok=True)
    target = tmp_path / "host-dir"
    target.mkdir()
    (target / "precious.txt").write_text("keep me")
    (ws.base / "link").symlink_to(target)
    (ws.base / ".cache").mkdir()
    os.mkfifo(ws.base / "pipe")
    (ws.base / "big.bin").write_bytes(b"x" * 500)
    (ws.base / "empty-dir").mkdir()
    notes = " ".join(ws.sanitize())
    for expected in ("link", ".cache", "pipe", "big.bin"):
        assert expected in notes
    assert sorted(p.name for p in ws.base.iterdir()) == ["ok.txt"]
    assert (target / "precious.txt").read_text() == "keep me"          # removing the link never touches what it pointed at


def test_sanitize_trims_to_the_workspace_limits_largest_first(ws, monkeypatch):
    import app.services.workspace as w
    monkeypatch.setattr(w, "MAX_FILES", 2)
    monkeypatch.setattr(w, "MAX_TOTAL_BYTES", 1000)
    ws.base.mkdir(parents=True, exist_ok=True)
    for name, size in (("a", 100), ("b", 400), ("c", 900)):
        (ws.base / name).write_bytes(b"x" * size)
    ws.sanitize()
    assert [f.path for f in ws.list()] == ["a", "b"]


def test_sanitize_on_a_missing_workspace_is_a_noop(ws):
    assert ws.sanitize() == []
