"""Safe access to the developer's REAL machine for the agent (host_* tools)."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from app.core.config import PROJECT_ROOT, env_bool, is_production

logger = logging.getLogger("research_agent.host_access")

MAX_PATH_CHARS = 1000
MAX_COMMAND_CHARS = 1000
MAX_WRITE_CHARS = 200_000
MAX_READ_BYTES = 2_000_000
MAX_LIST_ENTRIES = 300

DEFAULT_PROGRAMS = ("git", "gh", "railway", "python", "pip", "pytest", "node", "npm", "docker")
# Never allowed, not even through HOST_EXTRA_PROGRAMS: shells, file destroyers, interpreters of other shells.
NEVER_PROGRAMS = frozenset({
    "rm", "del", "erase", "rd", "rmdir", "format", "diskpart", "powershell", "pwsh", "cmd", "bash", "sh", "zsh", "wsl",
    "reg", "regedit", "net", "netsh", "sc", "schtasks", "takeown", "icacls", "cipher", "mshta", "wscript", "cscript",
    "certutil", "bitsadmin", "curl", "wget", "ssh", "scp", "sudo", "su", "runas", "env", "printenv", "set",
})
_PROGRAM_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,30}$")

SHELL_METACHARS = ("|", "&", ";", ">", "<", "`", "$(", "%", "\n", "\r", "\x00")


class HostAccessError(Exception):
    """A request was refused or failed. The message is plain English and safe to show to the model and the user."""


# ── settings ───────────────────────────────────────────────────────────────────────────────────────────────────
def _int_env(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int((os.getenv(name) or "").strip() or default)
    except ValueError:
        value = default
    return max(low, min(high, value))


def host_access_enabled() -> bool:
    return env_bool("HOST_ACCESS_ENABLED", False)


def command_timeout_seconds() -> int:
    return _int_env("HOST_COMMAND_TIMEOUT_SECONDS", 120, 5, 900)


def output_max_chars() -> int:
    return _int_env("HOST_OUTPUT_MAX_CHARS", 12000, 500, 100_000)


def max_commands_per_answer() -> int:
    return _int_env("HOST_MAX_COMMANDS_PER_ANSWER", 40, 1, 200)


def host_root() -> Path | None:
    """The validated root folder, or None. Real path, absolute, an existing directory, and not a drive/filesystem root."""
    raw = (os.getenv("HOST_ACCESS_ROOT") or "").strip().strip("\"'")
    if not raw or (not os.path.isabs(raw) and not re.match(r"^[A-Za-z]:[\\/]", raw)):
        return None
    try:
        real = Path(os.path.realpath(raw))
    except OSError:
        return None
    if not real.is_dir() or real.parent == real:
        return None
    return real


def unavailable_reason() -> str | None:
    """None when the host tools may be offered, else a plain-English reason (for logs and config validation)."""
    if not host_access_enabled():
        return "HOST_ACCESS_ENABLED is not true"
    if is_production():
        return "host access is never available when APP_ENV is staging or production"
    raw = (os.getenv("HOST_ACCESS_ROOT") or "").strip()
    if not raw:
        return "HOST_ACCESS_ROOT is not set"
    if host_root() is None:
        return (f"HOST_ACCESS_ROOT={raw!r} must be an absolute path to an existing folder that is not a drive or "
                "filesystem root (for example C:\\myprojects)")
    return None


def host_access_available() -> bool:
    return unavailable_reason() is None


# ── paths ──────────────────────────────────────────────────────────────────────────────────────────────────────
_DRIVE = re.compile(r"^([A-Za-z]):")
_SHORT_NAME = re.compile(r"~\d")                      # Windows 8.3 short names such as PROGRA~1
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
_BAD_CHARS = set('<>"|?*\x00\r\n')


def precheck_path_text(text: str, root_drive: str | None) -> tuple[bool, list[str]]:
    """Text-only checks on a path the model gave."""
    value = str(text if text is not None else "").strip()
    if not value:
        value = "."
    if len(value) > MAX_PATH_CHARS:
        raise HostAccessError("The path is too long.")
    if any(ch in _BAD_CHARS for ch in value):
        raise HostAccessError("The path contains characters that are not allowed.")
    if value.startswith(("\\\\", "//")):
        raise HostAccessError("Network (UNC) and device paths are not allowed.")
    absolute = value.startswith(("/", "\\"))
    drive = _DRIVE.match(value)
    rest = value
    if drive:
        letter = drive.group(1).upper()
        rest = value[2:]
        if not rest.startswith(("/", "\\")):
            raise HostAccessError("Drive-relative paths such as 'D:file' are not allowed.")
        if root_drive is None or letter != root_drive.upper():
            raise HostAccessError("That path is on a different drive than the allowed root folder.")
        absolute = True
    if ":" in rest:
        raise HostAccessError("Alternate data streams and ':' in paths are not allowed.")
    parts = [part for part in re.split(r"[\\/]+", rest) if part not in ("", ".")]
    for part in parts:
        if part == "..":
            raise HostAccessError("'..' is not allowed in paths. Use a path inside the allowed root folder.")
        if part.endswith((".", " ")):
            raise HostAccessError("Names that end with a dot or a space are not allowed.")
        if _SHORT_NAME.search(part):
            raise HostAccessError("8.3 short names (such as PROGRA~1) are not allowed. Use the full name.")
        if part.split(".", 1)[0].strip().upper() in _RESERVED:
            raise HostAccessError("Reserved device names (CON, NUL, COM1, ...) are not allowed.")
    return absolute, parts


def _norm(path: Path | str) -> str:
    return os.path.normcase(str(path))


def _inside(real: Path, root: Path) -> bool:
    try:
        return os.path.commonpath([_norm(real), _norm(root)]) == _norm(root)
    except ValueError:      # different drives
        return False


def _root_drive(root: Path) -> str | None:
    match = _DRIVE.match(str(root))
    return match.group(1) if match else None


def resolve_inside(path: str, root: Path | None = None) -> Path:
    """The real (symlinks and junctions resolved) path for `path`, which must stay inside the root."""
    base = root or host_root()
    if base is None:
        raise HostAccessError("Host access is not configured (HOST_ACCESS_ROOT).")
    absolute, parts = precheck_path_text(path, _root_drive(base))
    if absolute:
        text = str(path).strip()
        candidate = Path(text)
        if not candidate.is_absolute() and os.name != "nt":
            raise HostAccessError("Use a path inside the allowed root folder.")
    else:
        candidate = base.joinpath(*parts) if parts else base
    try:
        real = Path(os.path.realpath(candidate))
    except (OSError, ValueError) as exc:
        raise HostAccessError("That path could not be resolved.") from exc
    if not _inside(real, Path(os.path.realpath(base))):
        raise HostAccessError("That path is outside the allowed root folder (links that lead outside are not followed).")
    return real


def relative_display(real: Path, root: Path | None = None) -> str:
    base = Path(os.path.realpath(root or host_root() or "."))
    try:
        rel = os.path.relpath(real, base)
    except ValueError:
        return str(real)
    return "." if rel == "." else rel.replace("\\", "/")


# ── secret files ───────────────────────────────────────────────────────────────────────────────────────────────
_SECRET_EXTENSIONS = (".pem", ".key", ".pfx", ".p12", ".keystore", ".jks", ".ppk")
_SECRET_PREFIXES = (".env", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519")
_SECRET_NAMES = {".netrc", "_netrc", ".npmrc", ".pypirc", ".git-credentials", ".pgpass", ".htpasswd", ".dockercfg"}
_SECRET_DIRS = {".ssh", ".aws", ".gnupg", ".kube"}
_SECRET_WORDS = {"credential", "credentials", "secret", "secrets", "token", "tokens", "apikey", "apikeys"}


def is_secret_name(name: str) -> bool:
    """True for a file or folder name that must never be read or written (case-insensitive)."""
    lowered = name.casefold()
    if lowered.startswith(_SECRET_PREFIXES) or lowered.endswith(_SECRET_EXTENSIONS):
        return True
    if lowered in _SECRET_NAMES or lowered in _SECRET_DIRS:
        return True
    if lowered.startswith(("service-account", "service_account")) and lowered.endswith(".json"):
        return True
    return bool(_SECRET_WORDS & set(re.split(r"[^a-z0-9]+", lowered)))


def secret_reason(real: Path, root: Path | None = None, *, writing: bool = False) -> str | None:
    """Why this (already resolved) path is off limits, or None. Checks every part of the path below the root."""
    base = Path(os.path.realpath(root or host_root() or "."))
    try:
        parts = Path(os.path.relpath(real, base)).parts
    except ValueError:
        return "That path is outside the allowed root folder."
    lowered = [part.casefold() for part in parts]
    if ".git" in lowered:
        index = lowered.index(".git")
        if writing:
            return "Writing inside .git/ is not allowed. Use git commands instead."
        if lowered[index + 1:index + 2] == ["config"]:
            return "The git config file can hold credentials and is not readable."
    for part in parts:
        if is_secret_name(part):
            return "Files like .env, keys, tokens, credentials and secrets are never readable or writable by the agent."
    return None


def _check_final_link(candidate_text: str, root: Path) -> None:
    """The requested path itself must not be a link (a link is fine to read through, but never to overwrite)."""
    absolute, parts = precheck_path_text(candidate_text, _root_drive(root))
    target = Path(candidate_text.strip()) if absolute else root.joinpath(*parts)
    if os.path.islink(target):
        raise HostAccessError("That path is a link. Use the real file path instead.")


# ── files: list, read, write ───────────────────────────────────────────────────────────────────────────────────
_SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}


def list_dir(path: str = ".", max_depth: int = 1, root: Path | None = None) -> str:
    base = root or host_root()
    real = resolve_inside(path, base)
    reason = secret_reason(real, base)
    if reason:
        raise HostAccessError(reason)
    if not real.is_dir():
        raise HostAccessError("That path is not a folder.")
    depth = max(1, min(int(max_depth or 1), 3))
    lines: list[str] = []
    state = {"hidden": 0, "capped": False}
    real_base = Path(os.path.realpath(base))

    def walk(folder: Path, level: int) -> None:
        try:
            entries = sorted(os.scandir(folder), key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.casefold()))
        except OSError as exc:
            lines.append(f"{'  ' * (level - 1)}(cannot read this folder: {exc.strerror or 'error'})")
            return
        for entry in entries:
            if len(lines) >= MAX_LIST_ENTRIES:
                state["capped"] = True
                return
            indent = "  " * (level - 1)
            if is_secret_name(entry.name):
                state["hidden"] += 1
                continue
            if entry.is_symlink():
                lines.append(f"{indent}{entry.name}  (link, not followed)")
                continue
            if entry.is_dir(follow_symlinks=False):
                if entry.name in _SKIP_DIRS:
                    lines.append(f"{indent}{entry.name}/  (not listed)")
                    continue
                lines.append(f"{indent}{entry.name}/")
                if level < depth:
                    walk(Path(entry.path), level + 1)
            else:
                try:
                    size = entry.stat(follow_symlinks=False).st_size
                except OSError:
                    size = 0
                lines.append(f"{indent}{entry.name}  ({size:,} bytes)")

    walk(real, 1)
    head = f"Folder {relative_display(real, real_base)} (depth {depth}):"
    tail = []
    if state["hidden"]:
        tail.append(f"[{state['hidden']} secret-looking file(s) are hidden and can never be read.]")
    if state["capped"]:
        tail.append(f"[Only the first {MAX_LIST_ENTRIES} entries are shown. List a sub-folder for more.]")
    return "\n".join([head, *(lines or ["(empty)"]), *tail])


def read_text(path: str, max_chars: int = 20000, root: Path | None = None) -> tuple[str, bool]:
    """Returns (text, truncated). The text is NOT yet redacted: callers use clean_output()."""
    base = root or host_root()
    real = resolve_inside(path, base)
    reason = secret_reason(real, base)
    if reason:
        raise HostAccessError(reason)
    if not real.exists():
        raise HostAccessError("That file does not exist.")
    if not real.is_file():
        raise HostAccessError("That path is not a file. Use host_list_files for folders.")
    try:
        size = real.stat().st_size
        if size > MAX_READ_BYTES:
            raise HostAccessError(f"The file is too large to read ({size:,} bytes; limit {MAX_READ_BYTES:,}).")
        data = real.read_bytes()
    except OSError as exc:
        raise HostAccessError(f"The file could not be read ({exc.strerror or 'error'}).") from exc
    if b"\x00" in data[:4096]:
        raise HostAccessError("That looks like a binary file; only text files can be read.")
    limit = max(200, min(int(max_chars or 20000), output_max_chars()))
    text = data.decode("utf-8", errors="replace")
    return text[:limit], len(text) > limit


def check_write(path: str, content: str, root: Path | None = None) -> Path:
    """Validates a write and returns the real target path. Nothing is written."""
    base = root or host_root()
    if not isinstance(content, str):
        raise HostAccessError("The content must be text.")
    if len(content) > MAX_WRITE_CHARS:
        raise HostAccessError(f"The content is too long (limit {MAX_WRITE_CHARS:,} characters). Split it into smaller files.")
    if "\x00" in content:
        raise HostAccessError("Only text files can be written.")
    if contains_secret(content):
        raise HostAccessError("The content contains something that looks like a secret (token, key or password). Never write "
                              "secrets into files: use a placeholder and tell the user to set the real value in the service's dashboard.")
    real = resolve_inside(path, base)
    if _norm(real) == _norm(Path(os.path.realpath(base))):
        raise HostAccessError("That path is the root folder itself, not a file.")
    reason = secret_reason(real, base, writing=True)
    if reason:
        raise HostAccessError(reason)
    _check_final_link(path, Path(os.path.realpath(base)))
    if real.is_dir():
        raise HostAccessError("That path is an existing folder.")
    return real


def write_text(real: Path, content: str, root: Path | None = None) -> int:
    """Writes `real` (from check_write) atomically. Re-checks the rules right before writing."""
    base = Path(os.path.realpath(root or host_root()))
    again = Path(os.path.realpath(real))
    if not _inside(again, base) or secret_reason(again, base, writing=True):
        raise HostAccessError("That path is not allowed.")
    try:
        again.parent.mkdir(parents=True, exist_ok=True)
        if not _inside(Path(os.path.realpath(again.parent)), base):
            raise HostAccessError("That path is outside the allowed root folder.")
        temp = again.with_name(f".{again.name}.{os.getpid()}.tmp")
        with open(temp, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        os.replace(temp, again)
    except OSError as exc:
        raise HostAccessError(f"The file could not be written ({exc.strerror or 'error'}).") from exc
    return len(content.encode("utf-8"))


# ── redaction and sanitising of output ─────────────────────────────────────────────────────────────────────────
_SECRET_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"-----BEGIN [A-Z0-9 ]*(?:PRIVATE KEY|CERTIFICATE|PGP[A-Z ]*BLOCK)-----.*?(?:-----END [A-Z0-9 ]*-----|\Z)", re.S), "[REDACTED]"),
    (re.compile(r"github_pat_[A-Za-z0-9_]{20,}"), "[REDACTED]"),
    (re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"), "[REDACTED]"),
    (re.compile(r"AIza[0-9A-Za-z_\-]{20,}"), "[REDACTED]"),
    (re.compile(r"gsk_[A-Za-z0-9]{20,}"), "[REDACTED]"),
    (re.compile(r"sk-[A-Za-z0-9_\-]{16,}"), "[REDACTED]"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "[REDACTED]"),
    (re.compile(r"xox[abprs]-[A-Za-z0-9\-]{10,}"), "[REDACTED]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/\-]{20,}=*"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://[^\s/:@]+:)[^\s/@]+@"), r"\1[REDACTED]@"),
]
_ASSIGNMENT = re.compile(
    r"(?i)\b([A-Z0-9_\-]*(?:api[_-]?key|secret|token|password|passwd|private[_-]?key)[A-Z0-9_\-]*\s*[:=]\s*)(['\"]?)[^\s'\"]{6,}\2")
REDACTED = "[REDACTED]"


def secret_values_from_env() -> list[str]:
    """Values of this process's own secrets (so they are masked even when they have no recognisable shape)."""
    values = []
    for name, value in os.environ.items():
        if _is_secret_env(name, value) and len(value.strip()) >= 8:
            values.append(value.strip())
    return sorted(set(values), key=len, reverse=True)


def contains_secret(text: str) -> bool:
    """True when the text holds a recognisable secret (token shapes, private keys, passwords in URLs, or a value of this app's
    own secret variables). Used to refuse commands and file contents: secrets never travel through the model."""
    if not text:
        return False
    if any(value in text for value in secret_values_from_env()):
        return True
    return any(pattern.search(text) for pattern, _ in _SECRET_PATTERNS)


def redact(text: str) -> str:
    """Mask secret-looking values: known token shapes (ghp_, github_pat_, AIza, gsk_, sk-, private key blocks, ...),
    passwords inside URLs, `KEY=value` assignments, and the exact values of this app's own secret environment variables."""
    if not text:
        return text
    for value in secret_values_from_env():
        text = text.replace(value, REDACTED)
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return _ASSIGNMENT.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}{m.group(2)}", text)


def clean_output(text: str, limit: int | None = None) -> tuple[str, bool]:
    """Everything that leaves the machine towards the model, the logs or the saved chat goes through here:
    redact secret patterns, drop injection-looking lines (existing sanitiser), then cap. Returns (text, truncated)."""
    from app.agents.injection_check import sanitize_external_text   # imported late: it pulls in the guardrails module

    cap = limit or output_max_chars()
    cleaned = sanitize_external_text(redact(text or ""))
    cleaned = redact(cleaned)
    if len(cleaned) > cap:
        return cleaned[:cap], True
    return cleaned, False


# ── environment for the child process ──────────────────────────────────────────────────────────────────────────
_SECRET_SUFFIXES = ("_KEY", "_SECRET", "_TOKEN", "_PASSWORD", "_PASSWD", "_PASSPHRASE", "_CREDENTIALS", "_CREDENTIAL")
_SECRET_PREFIXES_ENV = ("GEMINI", "GOOGLE_API", "GROQ", "TAVILY", "SUPABASE", "JWT", "FERNET", "REDIS", "LANGSMITH",
                        "LANGCHAIN", "OPENAI", "ANTHROPIC", "API_KEY_ENCRYPTION", "DATABASE_URL", "MCP_", "SECRET")
_URL_WITH_PASSWORD = re.compile(r"://[^\s/:@]+:[^\s/@]+@")
_KEEP_ALWAYS = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "TMPDIR", "USERPROFILE", "HOME",
                "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
                "USERNAME", "USER", "LOGNAME", "LANG", "LC_ALL", "TERM", "OS", "NUMBER_OF_PROCESSORS",
                "PROCESSOR_ARCHITECTURE", "SSH_AUTH_SOCK", "NODE_PATH"}


def _is_secret_env(name: str, value: str = "") -> bool:
    upper = name.upper()
    if upper in _KEEP_ALWAYS:
        return False
    if upper.endswith(_SECRET_SUFFIXES) or upper.startswith(_SECRET_PREFIXES_ENV):
        return True
    if any(word in upper for word in ("SECRET", "PASSWORD", "PASSWD", "PRIVATE_KEY", "API_KEY", "APIKEY")):
        return True
    return bool(value and _URL_WITH_PASSWORD.search(value))


def scrubbed_env(source: dict[str, str] | None = None) -> dict[str, str]:
    """The environment the child process gets: the machine's normal variables (PATH, home folder, git credential helper
    settings, ...) without any app secret. The user's own git/gh login keeps working because it lives in the OS keychain
    or in the home folder, not in this app's .env."""
    env = {name: value for name, value in (source if source is not None else os.environ).items()
           if not _is_secret_env(name, value)}
    env["GIT_TERMINAL_PROMPT"] = "0"      # never hang on a password prompt that nobody can see
    env["PYTHONUTF8"] = "1"
    env["NO_COLOR"] = "1"
    return env


# ── commands ───────────────────────────────────────────────────────────────────────────────────────────────────
def allowed_programs() -> set[str]:
    extra = {item.strip().lower() for item in (os.getenv("HOST_EXTRA_PROGRAMS") or "").split(",") if item.strip()}
    safe_extra = {item for item in extra if _PROGRAM_NAME.match(item) and item not in NEVER_PROGRAMS}
    return set(DEFAULT_PROGRAMS) | safe_extra


def tokenize(command: str) -> list[str]:
    """Split a command line into arguments. Quotes group words; there are no escapes, no variables, no globbing."""
    args: list[str] = []
    current: list[str] = []
    quote = ""
    started = False
    for ch in command:
        if quote:
            if ch == quote:
                quote = ""
            else:
                current.append(ch)
        elif ch in ("'", '"'):
            quote, started = ch, True
        elif ch.isspace():
            if started or current:
                args.append("".join(current))
                current, started = [], False
        else:
            current.append(ch)
    if quote:
        raise HostAccessError("The command has an unclosed quote.")
    if started or current:
        args.append("".join(current))
    return args


_FORCE_PUSH = {"-f", "--force", "--force-with-lease", "--force-if-includes", "--mirror", "--delete", "-d", "--prune"}
_SECRET_FLAGS = {"--with-token", "--token", "--password", "--password-stdin", "--secret", "--api-key", "--apikey"}
_GIT_BLOCKED_SUBCOMMANDS = {"credential", "credential-store", "credential-cache", "daemon", "filter-branch", "upload-pack",
                            "receive-pack", "fast-import", "instaweb"}
_GIT_CONFIG_BLOCKED_KEYS = ("alias.", "core.sshcommand", "core.hookspath", "core.fsmonitor", "core.pager", "core.editor",
                            "credential.", "url.", "http.", "include", "gpg.", "diff.external", "filter.")
_GH_BLOCKED = {("auth", "token"), ("secret",), ("api",), ("repo", "delete"), ("ssh-key",), ("gpg-key",), ("extension",),
               ("extensions",), ("alias",), ("config",), ("variable",), ("codespace",), ("auth", "setup-git")}
_RAILWAY_BLOCKED = {"variables", "variable", "vars", "run", "shell", "ssh", "connect", "delete", "environment"}
_NPM_BLOCKED = {"publish", "unpublish", "deprecate", "token", "config", "set", "adduser", "login", "access", "owner", "team",
                "exec", "x", "dist-tag", "profile", "hook"}
_DOCKER_BLOCKED_SUBCOMMANDS = {"compose", "stack", "swarm", "plugin", "context", "trust", "secret", "config", "node", "service"}
_DOCKER_BLOCKED_FLAGS = ("--privileged", "--cap-add", "--device", "--pid", "--userns", "--ipc", "--security-opt",
                         "--volume", "--mount", "--volumes-from")


def _flag_name(arg: str) -> str:
    return arg.split("=", 1)[0].lower()


_FORCE_PUSH_LONG = ("--force", "--force-with-lease", "--force-if-includes", "--mirror", "--delete", "--prune")


def _is_long_prefix(name: str, options: tuple[str, ...]) -> bool:
    """git accepts any unambiguous abbreviation of a long option ('--forc' means '--force'), so a deny rule must match
    every prefix of at least three characters, not only the full spelling."""
    return name.startswith("--") and len(name) > 2 and any(option.startswith(name) for option in options)


def _non_flags(args: list[str]) -> list[str]:
    return [a for a in args if not a.startswith("-")]


def _deny_git(args: list[str]) -> str | None:
    if not args:
        return None
    if args[0].startswith("-"):
        if args[0] in ("--version", "--help", "-h"):
            return None
        return "Put no options before the git sub-command (for example, use 'git status', not 'git -C ... status' or 'git -c ...')."
    sub, rest = args[0].lower(), args[1:]
    lowered = [a.lower() for a in rest]
    if sub in _GIT_BLOCKED_SUBCOMMANDS:
        return f"'git {sub}' is not allowed."
    for arg in lowered:
        if arg.startswith(("--upload-pack", "--receive-pack", "--exec", "--config")) or "ext::" in arg:
            return "This git option can run other programs and is not allowed."
    if sub == "add":
        for raw in rest:
            name = _flag_name(raw)
            if name == "-f" or _is_long_prefix(name, ("--force",)) or (re.fullmatch(r"-[A-Za-z]+", raw) and "f" in raw[1:]):
                return ("'git add --force' is not allowed: it stages files that .gitignore keeps out (such as .env). "
                        "Fix .gitignore instead of forcing files in.")
    if sub == "push":
        for raw, arg in zip(rest, lowered):
            if (_flag_name(raw) in _FORCE_PUSH or _is_long_prefix(_flag_name(raw), _FORCE_PUSH_LONG)
                    or arg.startswith(("--force", "+")) or arg.startswith(":") and len(arg) > 1):
                return "Force pushes, deleting remote branches and mirror pushes are not allowed."
            if re.fullmatch(r"-[a-z]+", arg) and "f" in arg[1:]:
                return "Force pushes are not allowed."
    if sub == "config":
        if any(_flag_name(a) in ("--global", "--system", "--file", "-f", "--worktree", "--blob", "--edit", "-e") for a in rest):
            return "Changing global, system or file-based git config is not allowed. Use --local inside the repository."
        keys = [a for a in lowered if not a.startswith("-")]
        if any(key.startswith(_GIT_CONFIG_BLOCKED_KEYS) for key in keys):
            return "That git config key can run programs or change credentials and is not allowed."
    return None


def _deny_gh(args: list[str]) -> str | None:
    words = tuple(a.lower() for a in _non_flags(args)[:2])
    for blocked in _GH_BLOCKED:
        if words[:len(blocked)] == blocked:
            return f"'gh {' '.join(blocked)}' is not allowed (it exposes or changes secrets, or can do anything with your token)."
    if words[:2] == ("auth", "status") and any(_flag_name(a) in ("--show-token", "-t") for a in args):
        return "Showing the GitHub token is not allowed."
    return None


def _deny_railway(args: list[str]) -> str | None:
    words = [a.lower() for a in _non_flags(args)[:1]]
    if words and words[0] in _RAILWAY_BLOCKED:
        return ("'railway %s' is not allowed: it reads secrets or runs commands with your secrets. "
                "Paste secrets in the Railway dashboard yourself." % words[0])
    return None


def _deny_interpreter(program: str, args: list[str]) -> str | None:
    if program == "python":
        for arg in args:
            if arg == "-m" or not arg.startswith("-"):
                break                      # the module or script starts here; later flags belong to it
            if arg == "-" or (not arg.startswith("--") and "c" in arg[1:]):
                return "Inline code ('python -c') is not allowed. Write a script file and run it."
    if program == "node" and any(_flag_name(a) in ("-e", "--eval", "-p", "--print", "--input-type") for a in args):
        return "Inline code ('node -e') is not allowed. Write a script file and run it."
    if program == "pip" and _non_flags(args)[:1] == ["config"]:
        return "'pip config' is not allowed."
    if program == "npm" and (_non_flags(args)[:1] or [""])[0].lower() in _NPM_BLOCKED:
        return f"'npm {_non_flags(args)[0]}' is not allowed (it publishes, runs other packages or touches tokens)."
    return None


def _deny_docker(args: list[str]) -> str | None:
    words = [a.lower() for a in _non_flags(args)[:1]]
    if words and words[0] in _DOCKER_BLOCKED_SUBCOMMANDS:
        return f"'docker {words[0]}' is not allowed."
    for arg in args:
        low = arg.lower()
        short_volume = low.startswith("-v") and not low.startswith("--")
        if low.startswith(_DOCKER_BLOCKED_FLAGS) or short_volume or "docker.sock" in low:
            return ("This docker option (privileged mode, devices, bind mounts or the docker socket) is not allowed. "
                    "Copy files into the image with a Dockerfile instead.")
    return None


def _check_arguments(args: list[str], root: Path) -> str | None:
    """Rules for every program: secret flags, secret files, paths that leave the root."""
    for arg in args:
        if "\"" in arg or "^" in arg:
            return "Quote and caret characters inside arguments are not allowed."
        if _flag_name(arg) in _SECRET_FLAGS:
            return "Secrets are never passed through the agent. Paste them in the service's own dashboard or login prompt yourself."
        for piece in arg.split("=", 1) if arg.startswith("-") else [arg]:
            if not piece or piece.startswith("-") or " " in piece or "://" in piece or "@" in piece:
                continue
            pathish = "/" in piece or "\\" in piece or piece.startswith(".") or "." in piece
            if pathish:
                for segment in re.split(r"[\\/:]+", piece):      # ':' too, so 'HEAD:.env' is caught
                    if segment and is_secret_name(segment):
                        return "Arguments that name secret files (.env, keys, tokens, credentials) are not allowed."
            if re.match(r"^[A-Za-z]:", piece) and not re.match(r"^[A-Za-z]:[\\/]", piece):
                continue    # looks like a git refspec such as 'a:b', not a drive path
            if piece.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:[\\/]", piece):
                try:
                    resolve_inside(piece, root)
                except HostAccessError:
                    return f"The path argument {piece[:80]!r} is outside the allowed root folder."
            elif ".." in re.split(r"[\\/]+", piece):
                return "'..' in path arguments is not allowed."
    return None


@dataclass(frozen=True)
class PreparedCommand:
    command: str             # exactly what the user is asked to approve
    argv: tuple[str, ...]    # argv[0] is the resolved program path
    program: str             # allow-listed name, e.g. "git"
    cwd: Path                # real path inside the root


def prepare_command(command: str, cwd: str = ".", root: Path | None = None) -> PreparedCommand:
    """Parse and check one command line. Raises HostAccessError with a plain-English reason. Runs nothing."""
    base = root or host_root()
    if base is None:
        raise HostAccessError("Host access is not configured (HOST_ACCESS_ROOT).")
    raw = str(command or "")
    text = raw.strip()
    if not text:
        raise HostAccessError("There is no command to run.")
    if len(text) > MAX_COMMAND_CHARS:
        raise HostAccessError(f"The command is too long (limit {MAX_COMMAND_CHARS} characters).")
    for meta in SHELL_METACHARS:
        if meta in raw:        # the raw text, before strip(): a trailing line break is refused too
            shown = "a line break" if meta in ("\n", "\r") else repr(meta)
            raise HostAccessError(
                f"Shell characters are not allowed ({shown}). Run one plain program with plain arguments; there is no shell, "
                "so pipes, redirects, '&&', variables and '%' do not work. Run the steps as separate commands.")
    if contains_secret(text):
        raise HostAccessError("The command contains something that looks like a secret (token, key or password). Secrets are never "
                              "put in commands: the user logs in or pastes them in the service's own dashboard.")
    argv = tokenize(text)
    if not argv:
        raise HostAccessError("There is no command to run.")
    name = argv[0].lower()
    if any(ch in name for ch in ("/", "\\", ":")):
        raise HostAccessError("Give the program name only (for example 'git'), not a path.")
    for suffix in (".exe", ".cmd"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    if name in NEVER_PROGRAMS:
        raise HostAccessError(f"'{name}' is never allowed (shells, deleting files and reading secrets are blocked).")
    if name not in allowed_programs():
        raise HostAccessError(f"'{name}' is not on the allow-list. Allowed programs: {', '.join(sorted(allowed_programs()))}.")
    args = argv[1:]
    reason = (_deny_git(args) if name == "git" else _deny_gh(args) if name == "gh" else _deny_railway(args) if name == "railway"
              else _deny_docker(args) if name == "docker" else _deny_interpreter(name, args))
    reason = reason or _check_arguments(args, Path(os.path.realpath(base)))
    if reason:
        raise HostAccessError(reason)
    real_cwd = resolve_inside(cwd or ".", base)
    if not real_cwd.is_dir():
        raise HostAccessError("The working folder does not exist.")
    folder_reason = secret_reason(real_cwd, base, writing=True)
    if folder_reason:
        raise HostAccessError("The working folder is not allowed: " + folder_reason)
    env = scrubbed_env()
    exe = shutil.which(name, path=env.get("PATH"))
    if not exe:
        raise HostAccessError(f"'{name}' is not installed or not on the PATH of this computer.")
    return PreparedCommand(text, (exe, *args), name, real_cwd)


@dataclass
class CommandResult:
    exit_code: int | None
    output: str
    seconds: float
    timed_out: bool = False
    truncated: bool = False


def kill_process_tree(proc: subprocess.Popen) -> None:
    """Stop the process and everything it started."""
    try:
        if os.name == "nt":
            root = os.environ.get("SystemRoot") or r"C:\Windows"
            subprocess.run([os.path.join(root, "System32", "taskkill.exe"), "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True, timeout=15, check=False)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (OSError, subprocess.SubprocessError, ProcessLookupError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def run_argv(argv: list[str] | tuple[str, ...], cwd: Path | str, *, timeout: float, max_chars: int,
             env: dict[str, str] | None = None, tick: Callable[[], None] | None = None) -> CommandResult:
    """Run one process (never a shell)."""
    started = time.monotonic()
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(list(argv), cwd=str(cwd), env=env if env is not None else scrubbed_env(),
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, shell=False, **kwargs)
    except OSError as exc:
        raise HostAccessError(f"The program could not be started ({exc.strerror or 'error'}).") from exc
    chunks: list[bytes] = []
    kept = {"bytes": 0}
    keep_limit = max(max_chars * 4, 4096)

    def drain() -> None:
        assert proc.stdout is not None
        for block in iter(lambda: proc.stdout.read(4096), b""):
            if kept["bytes"] < keep_limit:
                chunks.append(block)
                kept["bytes"] += len(block)

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    timed_out = False
    last_tick = 0.0
    try:
        while proc.poll() is None:
            now = time.monotonic()
            if now - started > timeout:
                timed_out = True
                kill_process_tree(proc)
                break
            if tick is not None and now - last_tick >= 1.0:
                last_tick = now
                tick()
            time.sleep(0.05)
    except BaseException:
        kill_process_tree(proc)
        raise
    finally:
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            kill_process_tree(proc)
        reader.join(timeout=3)
    text = b"".join(chunks).decode("utf-8", errors="replace")
    return CommandResult(None if timed_out else proc.returncode, text, round(time.monotonic() - started, 1), timed_out,
                         kept["bytes"] >= keep_limit)


# ── git guard: nothing secret may be committed or pushed ───────────────────────────────────────────────────────
_TEMPLATE_ENV_NAMES = {".env.example", ".env.sample", ".env.template", ".env.dist"}


def is_committed_secret_name(path: str) -> bool:
    """True for a repository path that must never be committed: a real .env file, keys, credential files, ssh/cloud folders."""
    parts = [part for part in re.split(r"[\\/]+", path.strip()) if part]
    for index, part in enumerate(parts):
        lowered = part.casefold()
        last = index == len(parts) - 1
        if lowered in _SECRET_DIRS:
            return True
        if not last:
            continue
        if lowered in _TEMPLATE_ENV_NAMES:
            return False
        if (lowered.startswith(_SECRET_PREFIXES) or lowered.endswith(_SECRET_EXTENSIONS) or lowered in _SECRET_NAMES
                or (lowered.startswith(("service-account", "service_account")) and lowered.endswith(".json"))):
            return True
    return False


def _git_read(git_exe: str, args: list[str], cwd: Path, runner: Callable[..., "CommandResult"], max_chars: int) -> "CommandResult | None":
    """Run one read-only git command for the guard. None when git could not even start."""
    try:
        return runner([git_exe, *args], cwd, timeout=30, max_chars=max_chars, env=scrubbed_env())
    except HostAccessError:
        return None


def git_guard(prepared: "PreparedCommand", runner: Callable[..., "CommandResult"] | None = None) -> str | None:
    """Reason to refuse `git commit` / `git push`, or None."""
    if prepared.program != "git" or len(prepared.argv) < 2:
        return None
    sub = prepared.argv[1].lower()
    if sub not in ("commit", "push"):
        return None
    run = runner or run_argv
    git_exe = prepared.argv[0]
    listing = _git_read(git_exe, ["ls-files", "--cached", "-z"], prepared.cwd, run, 2_000_000)
    if listing is not None and listing.timed_out:
        return "Checking the tracked files took too long, so nothing was committed or pushed. Try again."
    if listing is not None and listing.exit_code == 0:
        bad = sorted({name for name in listing.output.split("\0") if name and is_committed_secret_name(name)})
        if bad:
            shown = ", ".join(bad[:5]) + (" ..." if len(bad) > 5 else "")
            return (f"Refused: secret files are tracked by git ({shown}). Nothing was committed or pushed. Ask the user to run "
                    "'git rm --cached <file>' themselves in their own terminal and to add the file to .gitignore (if it was ever "
                    "pushed before, its secrets must be rotated). Then continue.")
    if sub == "commit":
        diffs = [["diff", "--cached", "--no-color", "--no-ext-diff", "--no-textconv", "-U0"]]
        if any(arg in ("-a", "--all") or (re.fullmatch(r"-[A-Za-z]+", arg) and "a" in arg[1:]) for arg in prepared.argv[2:]):
            diffs.append(["diff", "--no-color", "--no-ext-diff", "--no-textconv", "-U0"])
        values = secret_values_from_env()
        for args in diffs:
            result = _git_read(git_exe, args, prepared.cwd, run, 2_000_000)
            if result is not None and result.exit_code == 0 and any(value in result.output for value in values):
                return ("Refused: the changes to be committed contain the value of one of this app's own secret settings (an API key "
                        "or token). Nothing was committed. Remove the secret from the file, read it from an environment variable "
                        "instead, and tell the user.")
    return None


# ── audit log ──────────────────────────────────────────────────────────────────────────────────────────────────
_audit_lock = threading.Lock()


def audit_path() -> Path:
    configured = (os.getenv("HOST_AUDIT_FILE") or "").strip()
    return Path(configured) if configured else PROJECT_ROOT / "data" / "host_audit.jsonl"


def audit(**fields: object) -> None:
    """Append one JSON line: timestamp, what was done, exit code."""
    entry = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), **fields}
    for key, value in list(entry.items()):
        if isinstance(value, str):
            entry[key] = redact(value)[:1200]
    try:
        path = audit_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with _audit_lock, open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        logger.warning("could not write the host audit log")
