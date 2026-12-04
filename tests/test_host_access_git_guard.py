"""Git guard of the host tools: no forced adds, no abbreviated force flags, and nothing secret is committed or pushed.

Almost everything uses a scripted runner (no real git). One test runs real, read-only git commands in a temp repository to
prove the guard understands git's real output; it is skipped when git is not installed.
"""
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from app.agents import host_tools
from app.services import host_access as host, host_approval
from app.services.host_approval import Approval


# ── fixtures ───────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def root(tmp_path, monkeypatch):
    folder = tmp_path / "root"
    (folder / "proj").mkdir(parents=True)
    monkeypatch.setenv("HOST_ACCESS_ENABLED", "true")
    monkeypatch.setenv("HOST_ACCESS_ROOT", str(folder))
    monkeypatch.setenv("WORKSPACE_TOOLS_ENABLED", "true")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("HOST_AUDIT_FILE", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(host.shutil, "which", lambda name, path=None: f"/fake/bin/{name}")
    return Path(os.path.realpath(folder))


def prepared(root, command="git commit -m x"):
    return host.prepare_command(command, "proj", root)


class ScriptedGit:
    """Answers the guard's read-only git calls. `tracked` is what `ls-files` prints, `staged` / `unstaged` what the diffs print."""

    def __init__(self, tracked=(), staged="", unstaged="", ls_exit=0, timed_out=False, start_error=False):
        self.tracked, self.staged, self.unstaged = list(tracked), staged, unstaged
        self.ls_exit, self.timed_out, self.start_error = ls_exit, timed_out, start_error
        self.calls = []

    def __call__(self, argv, cwd, *, timeout, max_chars, env, tick=None):
        if self.start_error:
            raise host.HostAccessError("The program could not be started (error).")
        args = list(argv[1:])
        self.calls.append(args)
        if args[0] == "ls-files":
            return host.CommandResult(self.ls_exit, "\0".join(self.tracked) + ("\0" if self.tracked else ""), 0.1, self.timed_out)
        if args[:2] == ["diff", "--cached"]:
            return host.CommandResult(0, self.staged, 0.1)
        return host.CommandResult(0, self.unstaged, 0.1)


# ── forced add and abbreviated force flags ─────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("command", ["git add -f .", "git add --force .", "git add -Af", "git add -fA .", "git add --forc .",
                                     "git add --f .", "git add -f proj", "git add --force=1 ."])
def test_forced_add_is_denied(root, command):
    with pytest.raises(host.HostAccessError, match="--force|force"):
        prepared(root, command)


@pytest.mark.parametrize("command", ["git add .", "git add -A", "git add -u", "git add app/main.py", "git add -n .", "git add --all"])
def test_normal_adds_still_work(root, command):
    assert prepared(root, command).program == "git"


@pytest.mark.parametrize("command", ["git push --forc", "git push --force-w", "git push --force-with", "git push --mir", "git push --del origin x",
                                     "git push --prune", "git push --fo", "git push -u --forc origin main"])
def test_abbreviated_force_flags_are_denied(root, command):
    with pytest.raises(host.HostAccessError):
        prepared(root, command)


@pytest.mark.parametrize("command", ["git push -u origin main", "git push origin main", "git push --follow-tags", "git push --set-upstream origin main",
                                     "git push --no-verify origin main", "git push --dry-run"])
def test_normal_pushes_still_work(root, command):
    assert prepared(root, command).program == "git"


# ── which repository paths count as secrets ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("path", [".env", "app/.env", ".env.local", ".env.production", "id_rsa", "keys/server.pem", "x/.ssh/config", ".netrc",
                                  "service-account-prod.json", "Private.KEY", "deploy\\.env", ".aws/credentials"])
def test_secret_names_are_recognised(path):
    assert host.is_committed_secret_name(path)


@pytest.mark.parametrize("path", [".env.example", "config/.env.sample", "app/.env.template", "app/services/token_service.py", "tests/test_secrets.py",
                                  "README.md", "docs/secrets.md", "app/api/api_key_service.py", "src/credentials_form.html"])
def test_ordinary_files_are_not_blocked(path):
    assert not host.is_committed_secret_name(path)


# ── git_guard with a scripted git ──────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("command", ["git commit -m x", "git push -u origin main"])
def test_tracked_env_file_blocks_commit_and_push(root, command):
    git = ScriptedGit(tracked=["app/main.py", ".env", ".env.example"])
    reason = host.git_guard(prepared(root, command), git)
    assert reason and ".env" in reason and "git rm --cached" in reason and "terminal" in reason


def test_env_example_alone_is_fine(root):
    assert host.git_guard(prepared(root), ScriptedGit(tracked=["app/main.py", ".env.example"])) is None
    assert host.git_guard(prepared(root, "git push origin main"), ScriptedGit(tracked=[".env.example"])) is None


def test_other_git_commands_are_not_checked(root):
    git = ScriptedGit(tracked=[".env"])
    for command in ("git status", "git add .", "git log", "git remote add origin https://github.com/x/y.git"):
        assert host.git_guard(prepared(root, command), git) is None
    assert git.calls == []


def test_non_git_programs_are_not_checked(root):
    git = ScriptedGit(tracked=[".env"])
    assert host.git_guard(host.prepare_command("python -m pytest -q", "proj", root), git) is None
    assert git.calls == []


def test_not_a_repository_stays_silent(root):
    assert host.git_guard(prepared(root), ScriptedGit(ls_exit=128)) is None       # the real git command reports it


def test_git_that_cannot_start_stays_silent(root):
    assert host.git_guard(prepared(root), ScriptedGit(start_error=True)) is None


def test_a_timeout_blocks(root):
    reason = host.git_guard(prepared(root), ScriptedGit(timed_out=True))
    assert reason and "too long" in reason


def test_own_secret_value_in_staged_changes_blocks_commit(root, monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "super-secret-value-0123456789abcdef")
    leaky = ScriptedGit(staged="+JWT = 'super-secret-value-0123456789abcdef'\n")
    reason = host.git_guard(prepared(root), leaky)
    assert reason and "secret" in reason and "super-secret-value" not in reason          # the value itself is never repeated
    assert host.git_guard(prepared(root), ScriptedGit(staged="+print('hello')\n")) is None


def test_push_does_not_scan_diffs(root, monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "super-secret-value-0123456789abcdef")
    git = ScriptedGit(staged="+x = 'super-secret-value-0123456789abcdef'")
    assert host.git_guard(prepared(root, "git push origin main"), git) is None
    assert all(call[0] == "ls-files" for call in git.calls)


def test_commit_a_also_scans_unstaged_changes(root, monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "super-secret-value-0123456789abcdef")
    unstaged = "+x = 'super-secret-value-0123456789abcdef'"
    assert host.git_guard(prepared(root, "git commit -am msg"), ScriptedGit(unstaged=unstaged))
    assert host.git_guard(prepared(root, "git commit --all -m msg"), ScriptedGit(unstaged=unstaged))
    plain = ScriptedGit(unstaged=unstaged)
    assert host.git_guard(prepared(root, "git commit -m msg"), plain) is None
    assert [call[0] for call in plain.calls] == ["ls-files", "diff"] and plain.calls[1][1] == "--cached"


def test_the_guard_never_lets_git_run_external_programs(root):
    git = ScriptedGit()
    host.git_guard(prepared(root, "git commit -am msg"), git)
    for args in git.calls:
        if args[0] == "diff":
            assert "--no-ext-diff" in args and "--no-textconv" in args


# ── the tools ────────────────────────────────────────────────────────────────────────────────────────────────
class FakeGate:
    def __init__(self):
        self.requests = []

    def request(self, tool, arguments, *, title, detail, config=None, call_id=None, preview=""):
        self.requests.append(tool)
        return Approval("a1", tool, host_approval.args_hash(tool, arguments), time.monotonic() + 60)


class Runner:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, cwd, *, timeout, max_chars, env, tick):
        self.calls.append(list(argv))
        return host.CommandResult(0, "done\n", 0.1)


def run_tool(root, guard, command="git commit -m x"):
    gate, runner = FakeGate(), Runner()
    specs = host_tools.host_tool_specs("owner-1", "chat-1", None, gate=gate, runner=runner, guard_runner=guard)
    tool = {spec.tool.name: spec.tool for spec in specs}["host_run_command"]
    return tool.invoke({"command": command, "cwd": "proj"}), gate, runner


def test_tool_refuses_before_asking_the_user(root):
    answer, gate, runner = run_tool(root, ScriptedGit(tracked=[".env"]))
    assert "Refused" in answer and "git rm --cached" in answer
    assert gate.requests == [] and runner.calls == []


def test_tool_runs_a_clean_commit_after_approval(root):
    answer, gate, runner = run_tool(root, ScriptedGit(tracked=["app/main.py", ".env.example"]))
    assert "Exit code 0" in answer and gate.requests == ["host_run_command"] and len(runner.calls) == 1


def test_tool_checks_again_after_the_user_approved(root):
    class Changing(ScriptedGit):                       # clean when the card is shown, a secret is tracked by the time it is allowed
        def __call__(self, argv, cwd, **kwargs):
            if argv[1] == "ls-files" and sum(1 for c in self.calls if c[0] == "ls-files") >= 1:
                self.tracked = [".env"]
            return super().__call__(argv, cwd, **kwargs)

    answer, gate, runner = run_tool(root, Changing(tracked=["app/main.py"]))
    assert gate.requests == ["host_run_command"] and "Refused" in answer and runner.calls == []


def test_other_commands_do_not_trigger_the_guard(root):
    guard = ScriptedGit(tracked=[".env"])
    answer, gate, runner = run_tool(root, guard, "git status")
    assert "Exit code 0" in answer and guard.calls == []


# ── real git, read-only, in a temp repository ───────────────────────────────────────────────────────────────────
GIT = shutil.which("git")


def _git(repo, *args):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run([GIT, *args], cwd=repo, check=True, capture_output=True, env=env)


@pytest.mark.skipif(GIT is None, reason="git is not installed")
def test_guard_understands_real_git_output(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / ".gitignore").write_text(".env\n")
    (repo / ".env").write_text("JWT_SECRET_KEY=real-secret-value-0123456789abcdef\n")
    (repo / ".env.example").write_text("JWT_SECRET_KEY=<generate>\n")
    (repo / "app.py").write_text("print('hi')\n")
    _git(repo, "add", ".")
    command = host.PreparedCommand("git commit -m x", (GIT, "commit", "-m", "x"), "git", repo)
    assert host.git_guard(command) is None                              # .env is ignored, .env.example is a template: allowed
    _git(repo, "add", "-f", ".env")                                     # what `git add -f` would have done
    reason = host.git_guard(command)
    assert reason and ".env" in reason and ".env.example" not in reason.replace("(", " ").split("tracked by git")[1].split(")")[0]
    _git(repo, "rm", "--cached", "-q", ".env")                          # what the user does in their own terminal
    assert host.git_guard(command) is None
    monkeypatch.setenv("JWT_SECRET_KEY", "real-secret-value-0123456789abcdef")
    (repo / "app.py").write_text("KEY = 'real-secret-value-0123456789abcdef'\n")
    _git(repo, "add", "app.py")
    leak = host.git_guard(command)
    assert leak and "secret" in leak
