"""The Docker sandbox. No Docker is needed: a fake `docker` program takes the same arguments, runs the command locally in the
mounted folder and records kills, so the real command line, the subprocess handling, the timeout, the output cap and the
clean-up are all exercised. (`python -m app.services.sandbox` is the self-test for a machine that has real Docker.)"""
import os
import stat
import sys
import time
from pathlib import Path

import pytest

import app.services.sandbox as sbx
from app.services.sandbox import DockerSandbox, SandboxError
from app.services.workspace import Workspace

OWNER = "user-1"
CONV = "11111111-1111-1111-1111-111111111111"

FAKE_DOCKER = r'''#!__PY__
import os, signal, subprocess, sys
args = sys.argv[1:]
log = os.environ["FAKE_DOCKER_DIR"]
def note(text):
    with open(os.path.join(log, "calls.log"), "a") as handle:
        handle.write(text + "\n")
if args[0] == "kill":
    note("kill " + args[1])
    try:
        pid = int(open(os.path.join(log, args[1] + ".pid")).read())
        os.killpg(pid, signal.SIGKILL)
    except (OSError, ValueError):
        pass
    sys.exit(0)
if os.environ.get("FAKE_DOCKER_FAIL"):
    sys.stderr.write(os.environ["FAKE_DOCKER_FAIL"] + "\n")
    sys.exit(125)
note("run " + " ".join(args))
name = args[args.index("--name") + 1]
host = args[args.index("-v") + 1].split(":/workspace")[0]
command = args[args.index(os.environ["SANDBOX_IMAGE"]) + 1:]
if command[0] == "python":
    command = [sys.executable] + command[1:]
child = subprocess.Popen(command, cwd=host, start_new_session=True)
open(os.path.join(log, name + ".pid"), "w").write(str(child.pid))
sys.exit(child.wait())
'''


@pytest.fixture
def fake_docker(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "docker"
    script.write_text(FAKE_DOCKER.replace("__PY__", sys.executable))
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    state = tmp_path / "docker-state"
    state.mkdir()
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_DOCKER_DIR", str(state))
    monkeypatch.setenv("SANDBOX_IMAGE", "research-agent-sandbox:latest")
    monkeypatch.delenv("SANDBOX_HOST_WORKSPACE_ROOT", raising=False)
    return state


@pytest.fixture
def ws(tmp_path):
    return Workspace(OWNER, CONV, root=tmp_path / "workspaces")


@pytest.fixture
def box(ws, fake_docker):
    return DockerSandbox(ws)


# ── the command line ─────────────────────────────────────────────────────────

def test_the_docker_command_is_locked_down(box, ws, monkeypatch):
    monkeypatch.setattr(os, "getuid", lambda: 0)          # even a root server must not start the program as root
    argv = box.argv("ra-sbx-1", ["python", "-"], stdin=True)
    joined = " ".join(argv)
    for required in ("--network none", "--read-only", "--cap-drop ALL", "--security-opt no-new-privileges", "--pull never",
                     "--pids-limit 128", "--memory 512m", "--memory-swap 512m", "--cpus 1", "--rm", "--ulimit core=0"):
        assert required in joined, required
    assert f"-v {ws.base}:/workspace:rw" in joined
    assert argv[-3:] == ["research-agent-sandbox:latest", "python", "-"]
    for forbidden in ("--privileged", "docker.sock", "--network host", "--cap-add", "--pid host", "--user 0", "--user root"):
        assert forbidden not in joined
    assert joined.count("-v ") == 1                                    # the workspace is the only mount


def test_the_program_never_runs_as_root(box, monkeypatch):
    monkeypatch.setattr(os, "getuid", lambda: 0)
    monkeypatch.setattr(os, "getgid", lambda: 0)
    assert box._user() == "10001:10001"
    monkeypatch.setattr(os, "getuid", lambda: 1234)
    monkeypatch.setattr(os, "getgid", lambda: 5678)
    assert box._user() == "1234:5678"
    monkeypatch.delattr(os, "getuid")
    assert box._user() == "10001:10001"


def test_a_root_server_hands_the_folder_to_the_program_user(box, ws, monkeypatch):
    ws.write_text("a/b.txt", "x")
    seen = []
    monkeypatch.setattr(os, "getuid", lambda: 0)
    monkeypatch.setattr(os, "lchown", lambda path, uid, gid: seen.append((Path(path).name, uid, gid)))
    box._prepare_dir()
    assert {name for name, _, _ in seen} >= {CONV, "a", "b.txt"} and {(u, g) for _, u, g in seen} == {(10001, 10001)}


@pytest.mark.parametrize("name,value", [("SANDBOX_IMAGE", "img --privileged"), ("SANDBOX_IMAGE", "-v /:/host"),
                                        ("SANDBOX_MEMORY", "512m;rm"), ("SANDBOX_MEMORY", "lots"), ("SANDBOX_CPUS", "all")])
def test_invalid_settings_are_refused(ws, fake_docker, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(SandboxError):
        DockerSandbox(ws)


def test_host_path_can_be_mapped_when_the_app_runs_in_a_container(ws, fake_docker, monkeypatch, tmp_path):
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path / "workspaces"))
    monkeypatch.setenv("SANDBOX_HOST_WORKSPACE_ROOT", "/srv/host-data/ws")
    assert DockerSandbox(ws)._host_dir() == f"/srv/host-data/ws/{OWNER}/{CONV}"


# ── running ──────────────────────────────────────────────────────────────────

def test_python_runs_and_reports_the_files_it_made(box, ws):
    ws.write_text("old.txt", "keep")
    result = box.run_python("open('out.csv','w').write('a,b\\n1,2')\nprint(6*7)")
    assert result.ok and result.output == "42" and result.exit_code == 0
    assert result.changed == ["out.csv"] and result.removed == []
    assert ws.read_text("out.csv")[0] == "a,b\n1,2"


def test_a_failing_program_returns_its_error_not_an_exception(box):
    result = box.run_python("raise ValueError('boom')")
    assert not result.ok and result.exit_code != 0 and "ValueError: boom" in result.output


def test_bash_runs_and_deleted_files_are_reported(box, ws):
    ws.write_text("gone.txt", "x")
    result = box.run_bash("echo hi > made.txt && rm gone.txt && cat made.txt")
    assert result.ok and result.output == "hi" and result.changed == ["made.txt"] and result.removed == ["gone.txt"]


def test_code_is_sent_through_stdin_not_on_the_command_line(box, fake_docker):
    box.run_python("print('SECRET-MARKER-123')")
    calls = (fake_docker / "calls.log").read_text()
    assert "SECRET-MARKER-123" not in calls and " -i " in calls


def test_an_endless_program_is_stopped_and_the_container_is_killed(box, fake_docker):
    started = time.monotonic()
    result = box.run_python("while True: pass", timeout=1)
    assert result.timed_out and result.exit_code is None and not result.ok
    assert time.monotonic() - started < 15
    assert "kill ra-sbx-" in (fake_docker / "calls.log").read_text()


def test_timeout_is_clamped_to_the_configured_maximum(box, monkeypatch):
    monkeypatch.setenv("SANDBOX_MAX_TIMEOUT_SECONDS", "2")
    started = time.monotonic()
    assert DockerSandbox(box.ws).run_python("while True: pass", timeout=9999).timed_out
    assert time.monotonic() - started < 15


def test_huge_output_is_capped_and_marked(box):
    result = box.run_python("import sys\nfor _ in range(60):\n    sys.stdout.write('x' * 100_000 + '\\n')")
    assert result.truncated and len(result.output) < sbx.OUTPUT_LIMIT + 200 and "omitted" in result.output


def test_leftovers_are_cleaned_after_a_run(box, ws, monkeypatch):
    monkeypatch.setattr("app.services.workspace.MAX_FILE_BYTES", 1000)
    result = box.run_python(
        "import os\nos.symlink('/etc/passwd', 'link.txt')\nos.mkdir('.cache')\nopen('.cache/x','w').write('h')\n"
        "os.mkfifo('pipe')\nopen('big.bin','wb').write(b'x'*5000)\nopen('ok.txt','w').write('fine')")
    assert [f.path for f in ws.list()] == ["ok.txt"]
    text = " ".join(result.notes)
    for expected in ("link.txt", ".cache", "pipe", "big.bin"):
        assert expected in text
    assert result.changed == ["ok.txt"]


def test_only_one_program_runs_at_a_time_in_a_chat(box, ws):
    import threading
    order = []
    def go(label):
        r = DockerSandbox(ws).run_python(f"import time; time.sleep(0.4); open('{label}.txt','w').write('1')")
        order.append((label, r.ok))
    threads = [threading.Thread(target=go, args=(n,)) for n in ("a", "b")]
    started = time.monotonic()
    for t in threads: t.start()
    for t in threads: t.join()
    assert time.monotonic() - started >= 0.75 and sorted(order) == [("a", True), ("b", True)]


# ── when it cannot run ───────────────────────────────────────────────────────

def test_missing_docker_is_a_clear_error(ws, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    with pytest.raises(SandboxError, match="not installed"):
        DockerSandbox(ws).run_python("print(1)")


def test_missing_image_tells_how_to_build_it(box, monkeypatch):
    monkeypatch.setenv("FAKE_DOCKER_FAIL", "Unable to find image 'research-agent-sandbox:latest' locally")
    with pytest.raises(SandboxError, match="docker build"):
        box.run_python("print(1)")


def test_docker_daemon_down_is_a_clear_error(box, monkeypatch):
    monkeypatch.setenv("FAKE_DOCKER_FAIL", "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?")
    with pytest.raises(SandboxError, match="not running"):
        box.run_bash("ls")


def test_switch_is_off_by_default(monkeypatch):
    monkeypatch.delenv("SANDBOX_ENABLED", raising=False)
    assert sbx.sandbox_enabled() is False
    monkeypatch.setenv("SANDBOX_ENABLED", "true")
    assert sbx.sandbox_enabled() is True
