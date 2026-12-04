"""Run a program for the agent inside a locked-down, throwaway Docker container, with only this chat's workspace visible."""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from app.services.workspace import MAX_FILE_BYTES, Workspace, workspace_root

logger = logging.getLogger("research_agent.sandbox")

SANDBOX_UID = 10001              # the unprivileged user programs run as when the server is root
OUTPUT_LIMIT = 12_000            # characters returned to the model
_READ_LIMIT = 200_000            # bytes kept while reading; the rest of a runaway program's output is dropped
_MEMORY = re.compile(r"^[1-9][0-9]{1,4}[mg]$")
_CPUS = re.compile(r"^[0-9](\.[0-9])?$")
_IMAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-/:@]{0,200}$")


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        return min(high, max(low, int(os.getenv(name, default))))
    except (TypeError, ValueError):
        return default


def sandbox_enabled() -> bool:
    return os.getenv("SANDBOX_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}


def docker_available() -> bool:
    return shutil.which("docker") is not None


class SandboxError(RuntimeError):
    """The program could not be run (as opposed to the program failing). The message is safe to show to the model."""


@dataclass
class RunResult:
    exit_code: int | None
    output: str
    timed_out: bool = False
    truncated: bool = False
    seconds: float = 0.0
    changed: list[str] = field(default_factory=list)      # files created or modified (relative paths)
    removed: list[str] = field(default_factory=list)      # files the program deleted
    notes: list[str] = field(default_factory=list)        # what sanitize() cleaned up

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


class DockerSandbox:
    """Runs programs for one workspace. Instances are cheap; the limits come from the environment."""

    _slots: threading.BoundedSemaphore | None = None
    _slots_size = 0
    _chat_locks: dict[str, threading.Lock] = {}
    _guard = threading.Lock()

    def __init__(self, workspace: Workspace):
        self.ws = workspace
        self.image = os.getenv("SANDBOX_IMAGE", "agentdesk-sandbox:latest")
        self.memory = os.getenv("SANDBOX_MEMORY", "512m")
        self.cpus = os.getenv("SANDBOX_CPUS", "1")
        self.default_timeout = _env_int("SANDBOX_TIMEOUT_SECONDS", 30, 1, 300)
        self.max_timeout = _env_int("SANDBOX_MAX_TIMEOUT_SECONDS", 120, 1, 600)
        if not _IMAGE.match(self.image) or not _MEMORY.match(self.memory) or not _CPUS.match(self.cpus):
            raise SandboxError("The sandbox settings (SANDBOX_IMAGE / SANDBOX_MEMORY / SANDBOX_CPUS) are not valid.")

    # -- the docker command ---------------------------------------------------------------------------------------
    def _host_dir(self) -> str:
        """The folder as the Docker daemon sees it."""
        host_root = os.getenv("SANDBOX_HOST_WORKSPACE_ROOT", "").strip()
        if not host_root:
            return str(self.ws.base)
        return str(Path(host_root) / self.ws.base.relative_to(workspace_root().resolve()))

    def _user(self) -> str:
        """The program never runs as root."""
        getuid, getgid = getattr(os, "getuid", None), getattr(os, "getgid", None)
        if not getuid or not getgid:                 # Windows / Docker Desktop: the daemon maps file ownership itself
            return f"{SANDBOX_UID}:{SANDBOX_UID}"
        return f"{SANDBOX_UID}:{SANDBOX_UID}" if getuid() == 0 else f"{getuid()}:{getgid()}"

    def _prepare_dir(self) -> None:
        """When the server is root and the program runs as SANDBOX_UID, that user must own the folder to write in it."""
        getuid = getattr(os, "getuid", None)
        if not getuid or getuid() != 0:
            return
        for folder, dirs, names in os.walk(self.ws.base, followlinks=False):
            for name in [".", *dirs, *names]:
                try:
                    os.lchown(os.path.join(folder, name), SANDBOX_UID, SANDBOX_UID)
                except OSError:
                    pass

    def argv(self, name: str, command: list[str], stdin: bool) -> list[str]:
        return [
            "docker", "run", "--rm", "--name", name, "--pull", "never",
            *(["-i"] if stdin else []),
            "--network", "none", "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", self._user(),
            "--memory", self.memory, "--memory-swap", self.memory, "--cpus", self.cpus, "--pids-limit", "128",
            "--ulimit", f"fsize={MAX_FILE_BYTES}", "--ulimit", "nofile=256", "--ulimit", "core=0",
            "-e", "HOME=/tmp", "-e", "MPLCONFIGDIR=/tmp", "-e", "MPLBACKEND=Agg", "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-v", f"{self._host_dir()}:/workspace:rw", "-w", "/workspace",
            self.image, *command,
        ]

    # -- running ----------------------------------------------------------------------------------------------------
    def run_python(self, code: str, timeout: int | None = None) -> RunResult:
        return self._run(["python", "-"], code, timeout)

    def run_bash(self, command: str, timeout: int | None = None) -> RunResult:
        return self._run(["bash", "-c", command], None, timeout)

    @classmethod
    def _slot(cls) -> threading.BoundedSemaphore:
        size = _env_int("SANDBOX_MAX_CONCURRENT", 2, 1, 16)
        with cls._guard:
            if cls._slots is None or cls._slots_size != size:
                cls._slots, cls._slots_size = threading.BoundedSemaphore(size), size
            return cls._slots

    @classmethod
    def _chat_lock(cls, key: str) -> threading.Lock:
        with cls._guard:
            return cls._chat_locks.setdefault(key, threading.Lock())

    def _snapshot(self) -> dict[str, tuple[int, float]]:
        return {info.path: (info.size, info.modified) for info in self.ws.list()}

    def _run(self, command: list[str], stdin_text: str | None, timeout: int | None) -> RunResult:
        if not docker_available():
            raise SandboxError("Docker is not installed on the server, so code cannot be run.")
        seconds = max(1, min(int(timeout or self.default_timeout), self.max_timeout))
        self.ws.base.mkdir(parents=True, exist_ok=True)
        with self._chat_lock(f"{self.ws.owner_id}/{self.ws.conversation_id}"):       # one program at a time per chat
            if not self._slot().acquire(timeout=20):
                raise SandboxError("The sandbox is busy. Try again in a moment.")
            try:
                self._prepare_dir()
                before = self._snapshot()
                result = self._execute(command, stdin_text, seconds)
                result.notes = self.ws.sanitize()
                after = self._snapshot()
            finally:
                self._slot().release()
        result.changed = sorted(path for path, meta in after.items() if before.get(path) != meta)
        result.removed = sorted(path for path in before if path not in after)
        return result

    def _execute(self, command: list[str], stdin_text: str | None, seconds: int) -> RunResult:
        name = f"ra-sbx-{uuid.uuid4().hex[:16]}"
        started = time.monotonic()
        proc = subprocess.Popen(self.argv(name, command, stdin_text is not None), stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        kept: list[bytes] = []
        state = {"bytes": 0, "dropped": False}

        def read_output() -> None:
            assert proc.stdout is not None
            for chunk in iter(lambda: proc.stdout.read(8192), b""):
                if state["bytes"] < _READ_LIMIT:
                    kept.append(chunk[: _READ_LIMIT - state["bytes"]])
                    state["dropped"] = state["dropped"] or len(chunk) > _READ_LIMIT - state["bytes"]
                else:
                    state["dropped"] = True       # keep draining so the program is not blocked, but do not store it
                state["bytes"] += len(chunk)

        def feed_input() -> None:
            try:
                assert proc.stdin is not None and stdin_text is not None
                proc.stdin.write(stdin_text.encode("utf-8"))
                proc.stdin.close()
            except (OSError, ValueError):
                pass

        threads = [threading.Thread(target=read_output, daemon=True)]
        if stdin_text is not None:
            threads.append(threading.Thread(target=feed_input, daemon=True))
        for thread in threads:
            thread.start()
        timed_out = False
        try:
            proc.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            self._kill(name, proc)
        for thread in threads:
            thread.join(timeout=5)
        text = b"".join(kept).decode("utf-8", errors="replace")
        truncated = state["dropped"] or len(text) > OUTPUT_LIMIT
        if len(text) > OUTPUT_LIMIT:
            head = OUTPUT_LIMIT // 2
            text = text[:head] + f"\n[... {len(text) - OUTPUT_LIMIT:,} characters omitted ...]\n" + text[-(OUTPUT_LIMIT - head):]
        code = None if timed_out else proc.returncode
        if code == 125 or (code == 126 and "docker" in text.lower()):
            raise SandboxError(self._docker_problem(text))
        return RunResult(code, text.strip(), timed_out, truncated, round(time.monotonic() - started, 2))

    def _kill(self, name: str, proc: subprocess.Popen) -> None:
        try:
            subprocess.run(["docker", "kill", name], capture_output=True, timeout=15, check=False)
        except (OSError, subprocess.SubprocessError):
            logger.warning("could not kill sandbox container %s", name)
        try:
            proc.kill()
        except OSError:
            pass

    def _docker_problem(self, text: str) -> str:
        lowered = text.lower()
        if "no such image" in lowered or "unable to find image" in lowered or "pull access denied" in lowered:
            return f"The sandbox image '{self.image}' is not built on the server (docker build -t {self.image} sandbox/)."
        if "permission denied" in lowered and "docker.sock" in lowered:
            return "The server is not allowed to use Docker (permission denied on the Docker socket)."
        if "cannot connect to the docker daemon" in lowered or "is the docker daemon running" in lowered:
            return "The Docker service is not running on the server."
        logger.warning("sandbox start failed: %s", text[:500])
        return "The sandbox could not start. See the server log."


def selftest() -> int:
    """`python -m app.services.sandbox`: checks on THIS machine that the sandbox works and is really locked down."""
    import tempfile

    if not docker_available():
        print("FAIL docker is not installed or not on PATH")
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        sandbox = DockerSandbox(Workspace("selftest", "selftest", root=Path(tmp)))
        checks = [
            ("runs python and writes a file", lambda: sandbox.run_python("open('hello.txt','w').write('hi'); print(1+1)"),
             lambda r: r.ok and r.output == "2" and "hello.txt" in r.changed),
            ("has the data libraries", lambda: sandbox.run_python("import pandas, matplotlib, openpyxl, pptx, docx, numpy; print('libs')"),
             lambda r: r.ok and r.output == "libs"),
            ("has no network", lambda: sandbox.run_python("import socket; s=socket.socket(); s.settimeout(3); s.connect(('1.1.1.1',80))"),
             lambda r: not r.ok),
            ("root filesystem is read-only", lambda: sandbox.run_bash("touch /etc/x"), lambda r: not r.ok),
            ("cannot see host files", lambda: sandbox.run_bash("ls /home /root 2>&1; test -e /etc/hostname && echo container-only"),
             lambda r: "container-only" in r.output),
            ("stops an endless loop", lambda: sandbox.run_python("while True: pass", timeout=3), lambda r: r.timed_out),
            ("limits memory", lambda: sandbox.run_python("x = bytearray(2_000_000_000)"), lambda r: not r.ok),
            ("removes links to the host", lambda: sandbox.run_bash("ln -s /etc/passwd link.txt"),
             lambda r: any("link.txt" in n for n in r.notes)),
        ]
        failed = 0
        for label, action, check in checks:
            try:
                ok = bool(check(action()))
            except SandboxError as exc:
                ok, label = False, f"{label} ({exc})"
            print(("PASS " if ok else "FAIL ") + label)
            failed += 0 if ok else 1
    print("All checks passed." if not failed else f"{failed} check(s) failed.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(selftest())
