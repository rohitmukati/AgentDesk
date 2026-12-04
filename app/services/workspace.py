"""Per-conversation workspace: the folder where uploads, files the agent creates and tool outputs live."""
from __future__ import annotations

import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        return min(high, max(low, int(os.getenv(name, default))))
    except (TypeError, ValueError):
        return default


MAX_FILE_BYTES = _env_int("WORKSPACE_MAX_FILE_BYTES", 10_000_000, 10_000, 100_000_000)
MAX_FILES = _env_int("WORKSPACE_MAX_FILES", 200, 1, 5_000)
MAX_TOTAL_BYTES = _env_int("WORKSPACE_MAX_TOTAL_BYTES", 100_000_000, 100_000, 2_000_000_000)
MAX_PATH_CHARS = 200
PROJECT_DIR = "project_files"     # read-only copies of a project's shared files inside a chat that belongs to the project
MAX_READ_CHARS = 100_000

_ID = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


class WorkspaceError(ValueError):
    """The request cannot be done. The message is safe to show to the user and to the model."""


@dataclass(frozen=True)
class FileInfo:
    path: str          # relative, always with "/" separators
    size: int
    modified: float    # unix time

    def as_dict(self) -> dict[str, object]:
        return {"path": self.path, "size": self.size, "modified": self.modified}


def workspace_root() -> Path:
    return Path(os.getenv("WORKSPACE_ROOT", "./data/workspaces")).expanduser()


def _check_id(value: str, what: str) -> str:
    value = str(value or "")
    if not _ID.match(value):
        raise WorkspaceError(f"Invalid {what}.")
    return value


class Workspace:
    """The files of one conversation of one user."""

    def __init__(self, owner_id: str, conversation_id: str, root: Path | None = None):
        self.owner_id = _check_id(owner_id, "owner id")
        self.conversation_id = _check_id(conversation_id, "conversation id")
        base = (root if root is not None else workspace_root()).resolve()
        self.base = base / self.owner_id / self.conversation_id

    # -- paths ----------------------------------------------------------------------------------------------------
    def _clean(self, path: str) -> str:
        raw = str(path or "").replace("\\", "/").strip()
        if not raw or "\x00" in raw or len(raw) > MAX_PATH_CHARS:
            raise WorkspaceError("Invalid file path.")
        if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
            raise WorkspaceError("Use a relative file path, for example 'report.md' or 'site/index.html'.")
        parts = [p for p in raw.split("/") if p not in ("", ".")]
        if not parts or any(p == ".." for p in parts):
            raise WorkspaceError("A file path cannot contain '..'.")
        if any(p.startswith(".") for p in parts):
            raise WorkspaceError("Hidden files and folders are not allowed.")
        return "/".join(parts)

    def _resolve(self, path: str) -> Path:
        rel = self._clean(path)
        target = self.base.joinpath(*rel.split("/"))
        # Refuse symlinks anywhere between the workspace and the file, then check containment once more.
        probe = self.base
        for part in rel.split("/"):
            probe = probe / part
            if probe.is_symlink():
                raise WorkspaceError("Links are not allowed.")
        try:
            target.resolve().relative_to(self.base.resolve())
        except ValueError:
            raise WorkspaceError("Invalid file path.") from None
        return target

    # -- reading --------------------------------------------------------------------------------------------------
    def _walk(self):
        """(path, stat) of every regular, non-hidden file."""
        if not self.base.is_dir():
            return
        for folder, dirs, names in os.walk(self.base, followlinks=False):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not os.path.islink(os.path.join(folder, d)))
            for name in sorted(names):
                full = Path(folder) / name
                if name.startswith(".") or full.is_symlink():
                    continue
                try:
                    stat = full.stat()
                except OSError:
                    continue
                if full.is_file():
                    yield full, stat

    def list(self) -> list[FileInfo]:
        return sorted((FileInfo(full.relative_to(self.base).as_posix(), st.st_size, st.st_mtime) for full, st in self._walk()),
                      key=lambda info: info.path)

    def exists(self, path: str) -> bool:
        return self._resolve(path).is_file()

    def read_bytes(self, path: str) -> bytes:
        target = self._resolve(path)
        if not target.is_file():
            raise WorkspaceError(f"File not found: {self._clean(path)}")
        return target.read_bytes()

    def read_text(self, path: str, max_chars: int = MAX_READ_CHARS) -> tuple[str, bool]:
        """(text, truncated). Binary files are refused instead of being decoded into garbage."""
        raw = self.read_bytes(path)
        if b"\x00" in raw[:8192]:
            raise WorkspaceError("That file is binary, not text.")
        text = raw.decode("utf-8", errors="replace")
        limit = max(1, min(max_chars, MAX_READ_CHARS))
        return text[:limit], len(text) > limit

    # -- writing --------------------------------------------------------------------------------------------------
    def total_bytes(self) -> int:
        return sum(info.size for info in self.list())

    def write_bytes(self, path: str, data: bytes) -> FileInfo:
        if len(data) > MAX_FILE_BYTES:
            raise WorkspaceError(f"A file may be at most {MAX_FILE_BYTES // 1_000_000} MB.")
        target = self._resolve(path)
        rel = self._clean(path)
        existing = target.stat().st_size if target.is_file() else None
        files = self.list()
        if existing is None and len(files) >= MAX_FILES:
            raise WorkspaceError(f"A workspace may hold at most {MAX_FILES} files.")
        if sum(f.size for f in files) - (existing or 0) + len(data) > MAX_TOTAL_BYTES:
            raise WorkspaceError(f"The workspace is full (limit {MAX_TOTAL_BYTES // 1_000_000} MB).")
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.replace(tmp, target)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        stat = target.stat()
        return FileInfo(rel, stat.st_size, stat.st_mtime)

    def write_text(self, path: str, text: str) -> FileInfo:
        return self.write_bytes(path, str(text).encode("utf-8"))

    def delete(self, path: str) -> bool:
        target = self._resolve(path)
        if not target.is_file():
            return False
        target.unlink()
        parent = target.parent
        while parent != self.base and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent
        return True

    def sanitize(self) -> list[str]:
        """Remove what a sandboxed program must not leave in the workspace and return a note for each removal."""
        notes: list[str] = []
        if not self.base.is_dir():
            return notes
        for folder, dirs, names in os.walk(self.base, followlinks=False):
            for name in list(dirs) + list(names):
                full = Path(folder) / name
                try:
                    if full.is_symlink():
                        full.unlink()
                        notes.append(f"removed link {full.relative_to(self.base).as_posix()}")
                    elif name.startswith("."):
                        shutil.rmtree(full, ignore_errors=True) if full.is_dir() else full.unlink()
                        notes.append(f"removed hidden entry {full.relative_to(self.base).as_posix()}")
                    elif not full.is_dir() and not full.is_file():
                        full.unlink()
                        notes.append(f"removed special file {full.relative_to(self.base).as_posix()}")
                except OSError:
                    continue
            dirs[:] = [d for d in dirs if (Path(folder) / d).exists() and not (Path(folder) / d).is_symlink()]
        files = sorted(self._walk(), key=lambda item: item[1].st_size, reverse=True)
        for full, st in list(files):
            if st.st_size > MAX_FILE_BYTES:
                full.unlink(missing_ok=True)
                files.remove((full, st))
                notes.append(f"removed {full.relative_to(self.base).as_posix()} (over the {MAX_FILE_BYTES // 1_000_000} MB file limit)")
        total = sum(st.st_size for _, st in files)
        while files and (len(files) > MAX_FILES or total > MAX_TOTAL_BYTES):
            full, st = files.pop(0)       # the largest remaining
            full.unlink(missing_ok=True)
            total -= st.st_size
            notes.append(f"removed {full.relative_to(self.base).as_posix()} (workspace over its limits)")
        for folder, dirs, names in os.walk(self.base, topdown=False):      # empty folders left behind
            if folder != str(self.base) and not dirs and not names:
                try:
                    os.rmdir(folder)
                except OSError:
                    pass
        return notes

    def delete_all(self) -> None:
        """Remove the whole workspace (used when the conversation is deleted)."""
        if self.base.is_dir():
            shutil.rmtree(self.base, ignore_errors=True)


def get_workspace(owner_id: str, conversation_id: str) -> Workspace:
    return Workspace(owner_id, conversation_id)
