#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
from collections import deque
import contextlib
import dataclasses
from dataclasses import dataclass, field
import functools
import glob
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import socket
import sqlite3
import ssl
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Iterable, Iterator, Literal, Protocol
import urllib.parse
import uuid

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

WorkerId = Literal["codex", "dsh"]
RunMode = Literal["scout", "ship", "review"]
WriteMode = Literal["scout", "ship"]
CodexEffort = Literal["low", "medium", "high", "xhigh", "max", "ultra"]
DshPermissionMode = Literal["read-only", "workspace-write", "danger-full-access"]
ApprovalPolicy = Literal["ask", "never"]
ThreadResolutionKind = Literal["matched", "ambiguous", "desktop_writer_lock", "not_found", "daemon_offline"]
AttachOutcomeStatus = Literal[
    "completed", "failed", "interrupted", "approval_required", "user_input_required", "thread_closed", "timeout"
]

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_INVALID_ARGS = 2
EXIT_LOCK_CONFLICT = 3
EXIT_IDLE_TIMEOUT = 124

NON_ORIGINATING_CLIENT_NAME = "codex-backend"
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
DEFAULT_MAX_WS_FRAME_BYTES = 16 * 1024 * 1024
MAX_INBOUND_WS_MESSAGE_BYTES = 64 * 1024 * 1024
MAX_WS_HANDSHAKE_BYTES = 65536
DEFAULT_DISCOVERY_TIMEOUT = 10.0
DEFAULT_ATTACH_TIMEOUT = 600.0
APPROVAL_DETAIL_GRACE_SECONDS = 0.05
OPT_OUT_NOTIFICATION_METHODS: tuple[str, ...] = (
    "item/agentMessage/delta",
    "item/reasoning/summaryTextDelta",
    "item/reasoning/textDelta",
    "item/plan/delta",
)
APPROVAL_REQUEST_METHODS: frozenset[str] = frozenset({
    "item/commandExecution/requestApproval",
    "item/fileChange/requestApproval",
    "item/permissions/requestApproval",
    "execCommandApproval",
    "applyPatchApproval",
})
USER_INPUT_REQUEST_METHODS: frozenset[str] = frozenset({
    "item/tool/requestUserInput",
    "mcpServer/elicitation/request",
})

CODEX_ALLOWED_EFFORTS: frozenset[str] = frozenset({"low", "medium", "high", "xhigh", "max", "ultra"})
CODEX_ALLOWED_SERVICE_TIERS: frozenset[str] = frozenset({"priority", "ultrafast", "ultra"})
CODEX_MODEL_SHORTHANDS: dict[str, str] = {
    "6.2sol": "gpt-6.2-sol", "62sol": "gpt-6.2-sol", "6.2s": "gpt-6.2-sol", "sol": "gpt-6.2-sol",
    "6.2a": "gpt-6.2-astra", "62a": "gpt-6.2-astra", "6.2astra": "gpt-6.2-astra", "astra": "gpt-6.2-astra",
}
CODEX_EFFORT_SHORTHANDS: dict[str, str] = {
    "l": "low", "lo": "low", "m": "medium", "med": "medium", "mid": "medium", "md": "medium",
    "h": "high", "hi": "high", "x": "xhigh", "xh": "xhigh", "xhi": "xhigh",
    "mx": "max", "u": "ultra", "ul": "ultra", "ult": "ultra",
}
SUBAGENT_DISPATCH_PREAMBLE = (
    "Dispatched as a subagent for a bounded slice; "
    "skip session-level workflow routers and execute the task directly."
)
DSH_PERMISSION_MODES: frozenset[str] = frozenset({"read-only", "workspace-write", "danger-full-access"})
DSH_APPROVAL_POLICIES: frozenset[str] = frozenset({"ask", "never"})
RECEIPT_REQUIRED_KEYS: tuple[str, ...] = (
    "summary", "changed_files", "verification", "assumptions_and_risks", "symbol_changes"
)
_NONEMPTY_STR = {"type": "string", "minLength": 1}
DEFAULT_RECEIPT_SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False, "required": list(RECEIPT_REQUIRED_KEYS),
    "properties": {
        "summary": _NONEMPTY_STR,
        "changed_files": {"type": "array", "items": _NONEMPTY_STR},
        "verification": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["command", "exit_code", "summary"],
            "properties": {"command": _NONEMPTY_STR, "exit_code": {"type": "integer"}, "summary": {"type": "string"}},
        }},
        "assumptions_and_risks": {"type": "array", "items": _NONEMPTY_STR},
        "symbol_changes": {"type": "array", "items": _NONEMPTY_STR},
    },
}
SLUG_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
JSON_FENCE_PATTERN = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)
SHELL_TOOL_NAMES: frozenset[str] = frozenset({
    "shell", "bash", "sh", "zsh", "exec", "exec_command", "run_command", "command", "terminal", "execute_command",
})
FILE_WRITE_TOOL_NAMES: frozenset[str] = frozenset({
    "write_file", "edit_file", "create_file", "delete_file", "apply_patch", "str_replace", "patch_file",
})
COMPACT_COMMAND_LIMIT = 120
OUTPUT_PREVIEW_LIMIT = 160
FULL_OUTPUT_PREVIEW_LIMIT = 400
SAFE_DISPOSABLE_NAMES: frozenset[str] = frozenset({
    ".codex-use", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".DS_Store",
})
_ENV_SCRUB_STATE = threading.local()


class ValidationError(Exception):
    pass


class LockConflictError(Exception):
    def __init__(self, message: str, lock_file: Path) -> None:
        super().__init__(message)
        self.lock_file = lock_file


class DriverRuntimeError(Exception):
    pass


class DaemonOfflineError(DriverRuntimeError):
    def __init__(self, message: str, endpoint: str) -> None:
        super().__init__(message)
        self.endpoint = endpoint


class WebSocketClosedError(DriverRuntimeError):
    pass


class JsonRpcError(DriverRuntimeError):
    def __init__(self, method: str, code: int | None, message: str, data: Any = None) -> None:
        super().__init__(f"{method} failed ({code}): {message}")
        self.method = method
        self.code = code
        self.rpc_message = message
        self.data = data


class _IdleTimeoutError(Exception):
    pass


@dataclass(frozen=True)
class CommandRecord:
    command: str
    exit_code: int | None
    status: str
    output_preview: str


@dataclass(frozen=True)
class ParsedEvents:
    session_id: str | None
    commands: list[CommandRecord]
    changed_files: list[str]
    errors: list[str]
    final_message: str
    usage: dict[str, Any] | None
    event_count: int


@dataclass(frozen=True)
class PreflightResult:
    worker: WorkerId
    ok: bool
    binary_path: str | None
    version: str | None
    cwd: str
    is_git_repo: bool
    git_root: str | None
    git_common_dir: str | None
    is_linked_worktree: bool
    auth_hint: str | None
    issues: list[str]


@dataclass(frozen=True)
class AuditSummary:
    worker: WorkerId
    mode: RunMode
    session_id: str | None
    exit_code: int
    commands: list[CommandRecord]
    changed_files: list[str]
    git_diff_files: list[str]
    errors: list[str]
    final_message: str | None
    receipt: dict[str, Any] | None
    receipt_valid: bool | None
    usage: dict[str, Any] | None
    raw_log: str
    command: list[str] = field(default_factory=list)
    status: str | None = None
    pre_existing_dirty_files: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class DaemonEndpoint:
    transport: Literal["unix", "tcp", "tls"]
    address: str
    host_header: str
    ws_path: str = "/rpc"
    port: int | None = None
    bearer_token: str | None = None
    is_custom_remote: bool = False

    def display(self) -> str:
        if self.transport == "unix":
            return self.address
        scheme = "wss" if self.transport == "tls" else "ws"
        clean_path = self.ws_path.split("?", 1)[0] or "/rpc"
        return f"{scheme}://{self.host_header}{clean_path}"


@dataclass(frozen=True)
class LoadedTuiThread:
    thread_id: str
    title: str
    cwd: str
    resolved_cwd: str
    git_root: str | None
    status: str
    active_flags: tuple[str, ...] = ()
    model: str | None = None
    originator: str | None = None
    source: str = "unknown"
    updated_at: int = 0
    created_at: int = 0

    def to_candidate_dict(self) -> dict[str, Any]:
        optional = (("active_flags", list(self.active_flags)), ("model", self.model), ("originator", self.originator), ("updated_at", self.updated_at))
        return {"thread_id": self.thread_id, "title": self.title, "cwd": self.cwd, "status": self.status, **{k: v for k, v in optional if v}}


@dataclass(frozen=True)
class ThreadResolution:
    kind: ThreadResolutionKind
    thread: LoadedTuiThread | None = None
    candidates: tuple[LoadedTuiThread, ...] = ()
    locked_thread_ids: tuple[str, ...] = ()
    endpoint: str | None = None
    detail: str = ""


@dataclass(frozen=True)
class DaemonTurnObservation:
    thread_id: str
    turn_id: str | None
    client_user_message_id: str
    dispatch_method: Literal["thread/queue/add", "turn/start"]
    queued_behind_active_turn: bool
    status: AttachOutcomeStatus
    commands: list[CommandRecord]
    changed_files: list[str]
    errors: list[str]
    final_message: str
    usage: dict[str, Any] | None
    approval_request: dict[str, Any] | None = None
    event_count: int = 0
    idle_timed_out: bool = False


@dataclass(frozen=True)
class AttachRequest:
    worker: WorkerId
    mode: WriteMode
    cwd: Path | None
    session_id: str | None = None
    select_latest: bool = False
    create: bool = False
    effort: str | None = None
    model: str | None = None
    fast: bool = False
    ultrafast: bool = False
    service_tier: str | None = None
    with_mcp: bool = False
    schema_path: Path | None = None
    output_last_message: Path | None = None
    images: tuple[Path, ...] = ()
    timeout: float = DEFAULT_ATTACH_TIMEOUT
    idle_timeout: float | None = None
    wait_for_approval: bool = False
    remote: str | None = None
    remote_auth_token_env: str | None = None


@dataclass(frozen=True)
class RunRequest:
    worker: WorkerId
    mode: WriteMode
    cwd: Path
    effort: str | None = None
    model: str | None = None
    fast: bool = False
    ultrafast: bool = False
    service_tier: str | None = None
    with_mcp: bool = False
    permission_mode: str | None = None
    approval_policy: str | None = None
    allow_danger: bool = False
    schema_path: Path | None = None
    output_last_message: Path | None = None
    add_dirs: tuple[Path, ...] = ()
    images: tuple[Path, ...] = ()


@dataclass(frozen=True)
class ResumeRequest(RunRequest):
    session_id: str = ""


@dataclass(frozen=True)
class ReviewRequest:
    worker: WorkerId
    cwd: Path
    base: str | None = None
    uncommitted: bool = False
    commit: str | None = None
    model: str | None = None
    has_prompt: bool = False
    output_last_message: Path | None = None


@dataclass(frozen=True)
class GitContext:
    is_git_repo: bool
    git_root: Path | None
    git_dir: Path | None
    git_common_dir: Path | None
    is_linked_worktree: bool
    head_sha: str | None = None


class WorkerAdapter(Protocol):
    name: WorkerId
    def preflight(self, cwd: Path) -> PreflightResult: ...
    def build_run_cmd(self, req: RunRequest) -> list[str]: ...
    def build_resume_cmd(self, req: ResumeRequest) -> list[str]: ...
    def build_review_cmd(self, req: ReviewRequest) -> list[str] | None: ...
    def parse_jsonl(self, lines: Iterable[str], preview_limit: int = OUTPUT_PREVIEW_LIMIT) -> ParsedEvents: ...


@contextlib.contextmanager
def _scrubbed_env_scope(*env_names: str | None) -> Iterator[None]:
    keys: set[str] = getattr(_ENV_SCRUB_STATE, "keys", None)
    if keys is None:
        keys = set()
        _ENV_SCRUB_STATE.keys = keys
    added = {name for name in env_names if name and name not in keys}
    keys.update(added)
    try:
        yield
    finally:
        keys.difference_update(added)


def _child_env(extra: dict[str, str] | None = None, strip_names: Iterable[str | None] = ()) -> dict[str, str]:
    env = os.environ.copy()
    for name in (getattr(_ENV_SCRUB_STATE, "keys", set()) | {n for n in strip_names if n}):
        env.pop(name, None)
    if extra:
        env.update(extra)
    return env


def _run_subproc(
    cmd: list[str], timeout: float = 5.0, extra_env: dict[str, str] | None = None, strip_names: Iterable[str | None] = ()
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, check=False, timeout=timeout,
            env=_child_env(extra=extra_env, strip_names=strip_names),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(args=cmd, returncode=127, stdout="", stderr=str(exc))


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _first_present(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _extract_thread_id(params: dict[str, Any]) -> str | None:
    tid = params.get("threadId") or params.get("conversationId") or _as_dict(params.get("thread")).get("id")
    return tid if isinstance(tid, str) and tid else None


def _user_msg_client_id(item: dict[str, Any]) -> Any:
    return item.get("clientId") or item.get("clientUserMessageId")


def _extract_usage(params: dict[str, Any]) -> dict[str, Any] | None:
    tu = params.get("tokenUsage")
    if not isinstance(tu, dict):
        return None
    return tu["last"] if isinstance(tu.get("last"), dict) else tu


def _apply_turn_terminal_status(turn_obj: dict[str, Any], errors: list[str]) -> AttachOutcomeStatus:
    raw = str(turn_obj.get("status") or "completed")
    if raw == "failed":
        _append_unique(errors, _extract_error_text(turn_obj.get("error")) or "turn_failed: Turn failed on Codex Layer A daemon.")
        return "failed"
    if raw == "interrupted":
        _append_unique(errors, "turn_interrupted: Turn was interrupted in live TUI.")
        return "interrupted"
    return "completed"


def _preview(text: Any, limit: int = OUTPUT_PREVIEW_LIMIT) -> str:
    if text is None:
        return ""
    if not isinstance(text, str):
        text = json.dumps(text, ensure_ascii=False)
    cleaned = text.strip()
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 3] + "..."


def _append_unique(items: list[str], value: str) -> None:
    if value and value not in items:
        items.append(value)


def _require_existing_dir(raw_cwd: str) -> Path:
    cwd = Path(raw_cwd)
    if not cwd.is_dir():
        raise ValidationError(f"Working directory does not exist: {cwd}")
    return cwd.resolve()


def _validate_session_id(session_id: str | None) -> str:
    cleaned = (session_id or "").strip()
    if not cleaned or not SLUG_PATTERN.match(cleaned):
        raise ValidationError(f"Invalid --session identifier {session_id!r}. Must match {SLUG_PATTERN.pattern}.")
    return cleaned


def _validate_git_ref_arg(value: str | None, flag_name: str) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned or cleaned.startswith("-") or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in cleaned):
        raise ValidationError(f"Invalid {flag_name} value {value!r}.")
    return cleaned


def _validate_visible_ascii(value: str, label: str) -> str:
    if not value or any(ord(ch) < 0x21 or ord(ch) > 0x7E for ch in value):
        raise ValidationError(f"Invalid {label}: must contain only visible US-ASCII without whitespace or control bytes.")
    return value


def _ensure_private_dir(base_parent: Path, leaf_name: str | None = None) -> Path:
    if leaf_name is None:
        if base_parent.is_symlink():
            raise ValidationError(f"Directory path must not be a symlink: {base_parent}")
        target = (base_parent.parent.resolve() / base_parent.name) if base_parent.name else base_parent.resolve()
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
    else:
        parent_real = base_parent.resolve()
        parent_real.mkdir(mode=0o700, parents=True, exist_ok=True)
        target = parent_real / leaf_name
        if not target.exists() and not target.is_symlink():
            target.mkdir(mode=0o700, exist_ok=True)
    try:
        st = os.lstat(target)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise DriverRuntimeError(f"Refusing symlinked or non-directory path: {target}")
        if hasattr(os, "getuid") and st.st_uid != os.getuid():
            raise DriverRuntimeError(f"Directory {target} is not owned by current UID {os.getuid()}.")
        os.chmod(target, 0o700)
    except OSError as exc:
        raise DriverRuntimeError(f"Cannot secure private directory {target}: {exc}") from exc
    return target


def _open_exclusive_private_file(path: Path) -> int:
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
        os.fchmod(fd, 0o600)
        return fd
    except OSError as exc:
        raise DriverRuntimeError(f"Cannot create private file {path}: {exc}") from exc


def _prepare_output_last_message_path(raw_path: str | None) -> Path | None:
    if not raw_path:
        return None
    raw = Path(raw_path).expanduser()
    abs_raw = raw if raw.is_absolute() else (Path.cwd() / raw)
    safe_path = abs_raw.parent.resolve() / abs_raw.name
    if raw.is_symlink() or abs_raw.is_symlink() or safe_path.is_symlink():
        raise ValidationError(f"--output-last-message must not be a symlink: {raw_path}")
    if safe_path.exists() and not safe_path.is_file():
        raise ValidationError(f"--output-last-message is not a regular file: {raw_path}")
    return safe_path


def _unlink_stale_output_file(path: Path | None) -> None:
    if path is not None:
        if path.is_symlink():
            raise ValidationError(f"--output-last-message must not be a symlink: {path}")
        path.unlink(missing_ok=True)


def _read_nofollow_regular_file(path: Path) -> str | None:
    try:
        fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with io.open(fd, "r", encoding="utf-8", errors="replace", closefd=False) as f:
            return f.read()
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)


def _write_nofollow_regular_file(path: Path, content: str) -> None:
    if path.is_symlink():
        raise DriverRuntimeError(f"Refusing to write through symlink: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except OSError as exc:
        raise DriverRuntimeError(f"Cannot write output file {path}: {exc}") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise DriverRuntimeError(f"Output path is not a regular file: {path}")
        os.fchmod(fd, 0o600)
        os.write(fd, content.encode("utf-8"))
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)


def _run_git(cwd: Path, args: list[str], timeout: float = 10.0) -> subprocess.CompletedProcess[str]:
    return _run_subproc(
        ["git", "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}", "-c", "protocol.file.allow=never", "-C", str(cwd), *args],
        timeout=timeout, extra_env={"GIT_TERMINAL_PROMPT": "0"},
    )


def _ensure_no_repo_git_filters(cwd: Path) -> None:
    pattern = r"^filter\..*\.(clean|smudge|process)$"
    checks = [(["config", "--local", "--includes", "--get-regexp", pattern], "Repository-local")]
    ctx = inspect_git_context(cwd)
    if ctx.is_linked_worktree and ctx.git_dir is not None and (ctx.git_dir / "config.worktree").is_file():
        checks.append((["config", "--file", str(ctx.git_dir / "config.worktree"), "--includes", "--get-regexp", pattern], "Worktree-local"))
    for git_args, label in checks:
        res = _run_git(cwd, git_args)
        if res.returncode == 0 and any(len(p) == 2 and p[1].strip() for line in res.stdout.splitlines() if (p := line.split(None, 1))):
            raise DriverRuntimeError(f"{label} git clean/smudge/process filters are configured; refusing execution.")


@functools.lru_cache(maxsize=256)
def _inspect_git_context_cached(resolved_cwd_str: str) -> GitContext:
    cwd = Path(resolved_cwd_str)
    for extra in (["HEAD"], []):
        res = _run_git(cwd, ["rev-parse", "--show-toplevel", "--git-dir", "--git-common-dir", *extra])
        lines = [line.strip() for line in res.stdout.splitlines() if line.strip()]
        if res.returncode == 0 and len(lines) >= 3:
            groot = Path(lines[0]).resolve()
            gdir = (Path(lines[1]) if Path(lines[1]).is_absolute() else (cwd / lines[1])).resolve()
            common = (Path(lines[2]) if Path(lines[2]).is_absolute() else (cwd / lines[2])).resolve()
            return GitContext(True, groot, gdir, common, gdir != common, lines[3] if len(lines) >= 4 else None)
        stderr_lower = (res.stderr or "").lower()
        if not extra or "not a git repository" in stderr_lower or ("head" not in stderr_lower and "unknown revision" not in stderr_lower):
            break
    return GitContext(False, None, None, None, False, None)


def clear_git_context_cache() -> None:
    _inspect_git_context_cached.cache_clear()


def inspect_git_context(cwd: Path) -> GitContext:
    return _inspect_git_context_cached(str(cwd.resolve())) if cwd.exists() else GitContext(False, None, None, None, False, None)


def ensure_local_git_exclude(cwd: Path, entry: str = ".codex-use/") -> bool:
    ctx = inspect_git_context(cwd)
    normalized = entry.strip()
    if not ctx.is_git_repo or ctx.git_common_dir is None or not normalized:
        return False
    exclude_path = ctx.git_common_dir / "info" / "exclude"
    exclude_path.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude_path.read_text(encoding="utf-8", errors="replace") if exclude_path.is_file() else ""
    lines = {line.strip() for line in existing.splitlines()}
    bare = normalized.rstrip("/")
    if normalized in lines or (bare and bare in lines):
        return False
    prefix = "" if (not existing or existing.endswith("\n")) else "\n"
    with exclude_path.open("a", encoding="utf-8") as f:
        f.write(f"{prefix}{normalized}\n")
    return True


def _maybe_exclude_local_prompt_dir(cwd: Path, prompt_file: str | None) -> bool:
    if not prompt_file or prompt_file == "-":
        return False
    ctx = inspect_git_context(cwd)
    if not ctx.is_git_repo or ctx.git_root is None:
        return False
    return ensure_local_git_exclude(cwd) if Path(prompt_file).resolve().is_relative_to((ctx.git_root / ".codex-use").resolve()) else False


def resolve_ship_lock_path(cwd: Path) -> Path:
    resolved = cwd.resolve()
    ctx = inspect_git_context(resolved)
    if ctx.is_git_repo and ctx.git_dir is not None and os.access(ctx.git_dir, os.W_OK):
        return ctx.git_dir / "codex-use-ship.lock"
    uid = os.getuid() if hasattr(os, "getuid") else 0
    lock_dir = _ensure_private_dir(Path(tempfile.gettempdir()), f"codex-use-locks-{uid}")
    return lock_dir / f"codex-use-ship-{hashlib.sha256(str(resolved).encode('utf-8')).hexdigest()[:16]}.lock"


@contextlib.contextmanager
def acquire_ship_lock(cwd: Path, mode: str) -> Iterator[Path]:
    lock_path = resolve_ship_lock_path(cwd)
    if lock_path.parent.is_symlink() or lock_path.is_symlink():
        raise DriverRuntimeError(f"Refusing symlinked ship lock path: {lock_path}")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    if fcntl is None:
        yield lock_path
        return
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0), 0o600)
    except OSError as exc:
        raise DriverRuntimeError(f"Cannot open ship lock {lock_path}: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or (hasattr(os, "getuid") and st.st_uid != os.getuid()):
            raise DriverRuntimeError(f"Unsafe ship lock inode at {lock_path}.")
        os.fchmod(fd, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise LockConflictError(f"Another ship invocation already holds the lock for {cwd.resolve()} ({lock_path}).", lock_path) from exc
        except OSError as exc:
            raise DriverRuntimeError(f"Failed to lock {lock_path}: {exc}") from exc
        payload = json.dumps({"pid": os.getpid(), "cwd": str(cwd.resolve()), "mode": mode, "acquired_at": int(time.time())})
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, payload.encode("utf-8"))
        os.fsync(fd)
        yield lock_path
    finally:
        for fn in (lambda: fcntl.flock(fd, fcntl.LOCK_UN), lambda: os.close(fd)):
            with contextlib.suppress(OSError):
                fn()


def _extract_error_text(payload: Any) -> str | None:
    if isinstance(payload, str):
        return payload.strip() or None
    if isinstance(payload, dict):
        code, msg = payload.get("code"), _first_present(payload, "message", "detail", "text")
        if isinstance(code, str) and isinstance(msg, str):
            return f"{code}: {msg}"
        for part in (msg, code):
            if isinstance(part, str) and part.strip():
                return part.strip()
    return None


def _extract_tool_arg(args: Any, keys: tuple[str, ...], allow_raw_str: bool = False) -> str | None:
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            return (args.strip() or None) if allow_raw_str else None
    if isinstance(args, dict):
        for key in keys:
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
            if allow_raw_str and isinstance(val, list) and all(isinstance(x, str) for x in val):
                return " ".join(val)
    return None


def _validate_json_schema_node(value: Any, schema: dict[str, Any]) -> bool:
    expected = schema.get("type")
    if expected == "object":
        if not isinstance(value, dict):
            return False
        props, req_keys = _as_dict(schema.get("properties")), schema.get("required") if isinstance(schema.get("required"), list) else []
        if any(k not in value for k in req_keys) or (schema.get("additionalProperties") is False and not set(value).issubset(props)):
            return False
        if any(k in props and isinstance(props[k], dict) and not _validate_json_schema_node(v, props[k]) for k, v in value.items()):
            return False
    elif expected == "array":
        items = schema.get("items")
        if not isinstance(value, list) or (isinstance(items, dict) and not all(_validate_json_schema_node(it, items) for it in value)):
            return False
    elif expected == "string":
        if not isinstance(value, str) or (isinstance(schema.get("minLength"), int) and len(value) < schema["minLength"]):
            return False
    elif expected == "integer" and _as_int(value) is None:
        return False
    elif expected == "number" and (not isinstance(value, (int, float)) or isinstance(value, bool)):
        return False
    elif expected == "boolean" and not isinstance(value, bool):
        return False
    return not (isinstance(schema.get("enum"), list) and value not in schema["enum"])


def _validate_receipt_shape(data: dict[str, Any]) -> bool:
    return _validate_json_schema_node(data, DEFAULT_RECEIPT_SCHEMA)


def parse_receipt(final_message: str, schema: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, bool | None]:
    stripped = final_message.strip()
    if not stripped:
        return None, None
    candidate: Any = None
    try:
        candidate = json.loads(stripped)
    except json.JSONDecodeError:
        if match := JSON_FENCE_PATTERN.search(stripped):
            with contextlib.suppress(json.JSONDecodeError):
                candidate = json.loads(match.group(1))
    if not isinstance(candidate, dict):
        return None, None
    if schema is None:
        return candidate, _validate_receipt_shape(candidate)
    is_default = _as_dict(schema.get("properties")).keys() == set(RECEIPT_REQUIRED_KEYS)
    valid = (_validate_receipt_shape(candidate) and _validate_json_schema_node(candidate, schema)) if is_default else _validate_json_schema_node(candidate, schema)
    return candidate, valid


def _normalize_codex_model(model: str | None) -> str | None:
    return None if model is None else CODEX_MODEL_SHORTHANDS.get(model.strip().lower(), model)


def _validate_codex_effort(effort: str) -> CodexEffort:
    normalized = CODEX_EFFORT_SHORTHANDS.get(effort.strip().lower(), effort.strip().lower())
    if normalized not in CODEX_ALLOWED_EFFORTS:
        raise ValidationError(f"Unsupported Codex reasoning effort {effort!r}. Allowed values: {', '.join(sorted(CODEX_ALLOWED_EFFORTS))}.")
    return normalized  # type: ignore[return-value]


def _validate_codex_service_tier(service_tier: str | None) -> str | None:
    if service_tier is None:
        return None
    normalized = service_tier.strip().lower()
    if normalized not in CODEX_ALLOWED_SERVICE_TIERS:
        raise ValidationError(f"Unsupported Codex service tier {service_tier!r}. Allowed values: {', '.join(sorted(CODEX_ALLOWED_SERVICE_TIERS))}.")
    return normalized


def _resolve_requested_service_tier(fast: bool = False, ultrafast: bool = False, service_tier: str | None = None) -> str | None:
    if fast and ultrafast:
        raise ValidationError("--fast and --ultrafast are mutually exclusive.")
    if service_tier is not None:
        validated = _validate_codex_service_tier(service_tier)
        if (fast and validated != "priority") or (ultrafast and validated != "ultrafast"):
            raise ValidationError("Conflicting service tier flags.")
        return validated
    return "ultrafast" if ultrafast else ("priority" if fast else None)


def _validate_positive_timeout(value: float | None, flag_name: str) -> float | None:
    if value is not None and value <= 0:
        raise ValidationError(f"{flag_name} must be greater than 0.")
    return value


def _apply_prompt_preamble(prompt: str, raw_prompt: bool = False) -> str:
    if raw_prompt:
        return prompt
    first_line = prompt.lstrip().splitlines()[0] if prompt.strip() else ""
    if "session-level workflow routers" in first_line or first_line.startswith("Dispatched as a subagent"):
        return prompt
    return f"{SUBAGENT_DISPATCH_PREAMBLE}\n\n{prompt}"


def _resolve_codex_binary(standalone_path: Path | None = None) -> tuple[str | None, str]:
    if which_path := shutil.which("codex"):
        return which_path, "path"
    candidate = standalone_path or (Path.home() / ".codex" / "packages" / "standalone" / "current" / "bin" / "codex")
    return (str(candidate), "standalone") if (candidate.is_file() and os.access(candidate, os.X_OK)) else (None, "missing")


def _codex_command_binary() -> str:
    binary, source = _resolve_codex_binary()
    return binary if source == "standalone" and binary is not None else "codex"


def _reject_codex_dsh_only_flags(permission_mode: str | None, approval_policy: str | None, allow_danger: bool) -> None:
    if permission_mode is not None or approval_policy is not None or allow_danger:
        raise ValidationError("--permission-mode, --approval-policy, and --allow-danger are only supported for --worker dsh.")


def _iter_jsonl_dicts(lines: Iterable[str]) -> Iterator[dict[str, Any]]:
    for raw in lines:
        if stripped := raw.strip():
            with contextlib.suppress(json.JSONDecodeError):
                if isinstance((obj := json.loads(stripped)), dict):
                    yield obj


def _ingest_item(
    item: dict[str, Any], commands: list[CommandRecord], changed_files: list[str], errors: list[str], preview_limit: int
) -> str | None:
    itype = item.get("type")
    if itype in {"commandExecution", "command_execution"}:
        exit_code = _as_int(_first_present(item, "exitCode", "exit_code"))
        out = _first_present(item, "aggregatedOutput", "aggregated_output", "output") or ""
        commands.append(CommandRecord(str(item.get("command") or ""), exit_code, str(item.get("status") or ""), _preview(out, limit=preview_limit)))
    elif itype in {"fileChange", "file_change"}:
        if isinstance(item.get("path"), str):
            _append_unique(changed_files, item["path"])
        for entry in (item.get("changes") if isinstance(item.get("changes"), list) else ()):
            path = entry if isinstance(entry, str) else (_first_present(entry, "path", "file", "file_path") if isinstance(entry, dict) else None)
            if isinstance(path, str):
                _append_unique(changed_files, path)
    elif itype in {"agentMessage", "agent_message"}:
        if isinstance(item.get("text"), str):
            return item["text"] or None
        content = item.get("content")
        if isinstance(content, str):
            return content or None
        if isinstance(content, list):
            return "\n".join(b if isinstance(b, str) else b["text"] for b in content if isinstance(b, str) or (isinstance(b, dict) and isinstance(b.get("text"), str))) or None
    elif itype == "error":
        _append_unique(errors, _extract_error_text(item) or str(item))
    return None


def _build_preflight_result(
    worker: WorkerId, binary: str | None, missing_msg: str, cwd: Path, auth_hint: str | None, extra_issues: list[str] | None = None
) -> PreflightResult:
    issues, version = ([] if binary else [missing_msg]), None
    if binary:
        res = _run_subproc([binary, "--version"], timeout=5.0)
        out = (res.stdout or res.stderr).strip()
        version = out.splitlines()[0].strip() if (out and not (res.returncode == 127 and not res.stdout)) else None
    git_ctx = inspect_git_context(cwd)
    if not cwd.exists():
        issues.append(f"Working directory does not exist: {cwd}")
    elif not git_ctx.is_git_repo:
        issues.append(f"Working directory is not inside a git repository: {cwd}")
    issues.extend(extra_issues or ())
    return PreflightResult(
        worker, not issues, binary, version, str(cwd.resolve()) if cwd.exists() else str(cwd),
        git_ctx.is_git_repo, str(git_ctx.git_root) if git_ctx.git_root else None,
        str(git_ctx.git_common_dir) if git_ctx.git_common_dir else None, git_ctx.is_linked_worktree, auth_hint, issues,
    )


class CodexAdapter:
    name: WorkerId = "codex"

    def preflight(self, cwd: Path) -> PreflightResult:
        binary, _ = _resolve_codex_binary()
        auth_hint, extra = ("OPENAI_API_KEY set" if os.environ.get("OPENAI_API_KEY") else None), []
        if binary is not None:
            res = _run_subproc([binary, "login", "status"], timeout=5.0)
            if res.returncode == 127 and "timed out" in res.stderr.lower():
                auth_hint = "status probe timed out"
            else:
                lines = (res.stdout or res.stderr).strip().splitlines()
                auth_hint = lines[0].strip() if lines else None
                if res.returncode != 0 and not os.environ.get("OPENAI_API_KEY"):
                    extra.append(f"Codex authentication check failed ({auth_hint or 'not logged in'}). Run `codex login` or export OPENAI_API_KEY.")
        return _build_preflight_result(self.name, binary, "codex CLI binary not found in PATH or Codex Desktop standalone bundle.", cwd, auth_hint, extra)

    @staticmethod
    def _append_config_opts(cmd: list[str], effort: str | None, with_mcp: bool, tier: str | None) -> None:
        if effort is not None:
            cmd.extend(["-c", f'model_reasoning_effort="{effort}"'])
        cmd.extend(["-c", 'shell_environment_policy.inherit="core"'])
        if not with_mcp:
            cmd.extend(["-c", "mcp_servers={}"])
        if tier is not None:
            cmd.extend(["-c", f'service_tier="{tier}"'])

    def build_run_cmd(self, req: RunRequest) -> list[str]:
        _reject_codex_dsh_only_flags(req.permission_mode, req.approval_policy, req.allow_danger)
        effort, tier, model = _validate_codex_effort(req.effort or "medium"), _resolve_requested_service_tier(req.fast, req.ultrafast, req.service_tier), _normalize_codex_model(req.model)
        cmd = [_codex_command_binary(), "exec", "-s", "read-only" if req.mode == "scout" else "workspace-write", "-C", str(req.cwd)]
        self._append_config_opts(cmd, effort, req.with_mcp, tier)
        cmd.append("--json")
        cmd.extend(["-o", str(req.output_last_message)] if req.output_last_message is not None else [])
        cmd.extend(["--output-schema", str(req.schema_path)] if req.schema_path is not None else [])
        cmd.extend(["-m", model] if model else [])
        for extra_dir in req.add_dirs:
            cmd.extend(["--add-dir", str(extra_dir)])
        for img in req.images:
            cmd.extend(["--image", str(img)])
        return [*cmd, "-"]

    def build_resume_cmd(self, req: ResumeRequest) -> list[str]:
        _reject_codex_dsh_only_flags(req.permission_mode, req.approval_policy, req.allow_danger)
        if req.add_dirs:
            raise ValidationError("codex exec resume does not support --add-dir.")
        sid = _validate_session_id(req.session_id)
        effort = _validate_codex_effort(req.effort) if req.effort is not None else None
        tier, model = _resolve_requested_service_tier(req.fast, req.ultrafast, req.service_tier), _normalize_codex_model(req.model)
        cmd = [_codex_command_binary(), "exec", "resume", sid, "--json"]
        cmd.extend(["-o", str(req.output_last_message)] if req.output_last_message is not None else [])
        cmd.extend(["--output-schema", str(req.schema_path)] if req.schema_path is not None else [])
        cmd.extend(["-c", 'sandbox_mode="read-only"'] if req.mode == "scout" else [])
        self._append_config_opts(cmd, effort, req.with_mcp, tier)
        cmd.extend(["-m", model] if model else [])
        for img in req.images:
            cmd.extend(["--image", str(img)])
        return [*cmd, "-"]

    def build_review_cmd(self, req: ReviewRequest) -> list[str] | None:
        if sum(bool(x) for x in (req.base is not None, req.uncommitted, req.commit is not None)) > 1:
            raise ValidationError("Specify at most one of --base, --uncommitted, or --commit.")
        base, commit, model = _validate_git_ref_arg(req.base, "--base"), _validate_git_ref_arg(req.commit, "--commit"), _normalize_codex_model(req.model)
        cmd = [_codex_command_binary(), "exec", "review", "-c", 'shell_environment_policy.inherit="core"', "--json"]
        cmd.extend(["--base", base] if base is not None else (["--commit", commit] if commit is not None else ["--uncommitted"]))
        cmd.extend(["-o", str(req.output_last_message)] if req.output_last_message is not None else [])
        cmd.extend(["-m", model] if model else [])
        return [*cmd, "-"] if req.has_prompt else cmd

    def parse_jsonl(self, lines: Iterable[str], preview_limit: int = OUTPUT_PREVIEW_LIMIT) -> ParsedEvents:
        session_id, commands, changed_files, errors, final_message, usage = None, [], [], [], "", None
        events = list(_iter_jsonl_dicts(lines))
        attach_tid = attach_cid = attach_turn_id = attach_status = None
        attach_queued = False

        for obj in events:
            otype = obj.get("type")
            if otype in {"attach.session", "attach.turn"}:
                attach_tid = obj["thread_id"] if isinstance(obj.get("thread_id"), str) and obj["thread_id"] else attach_tid
                if otype == "attach.session" and isinstance(obj.get("client_user_message_id"), str) and obj["client_user_message_id"]:
                    attach_cid = obj["client_user_message_id"]
                elif otype == "attach.turn":
                    attach_turn_id = obj["turn_id"] if isinstance(obj.get("turn_id"), str) and obj["turn_id"] else attach_turn_id
                    attach_queued = obj["queued_behind_active_turn"] if isinstance(obj.get("queued_behind_active_turn"), bool) else attach_queued
                    attach_status = obj["status"] if isinstance(obj.get("status"), str) and obj["status"] else attach_status

        if attach_turn_id is None and attach_cid is not None:
            for obj in events:
                if obj.get("method") in {"item/started", "item/completed"}:
                    p, it = _as_dict(obj.get("params")), _as_dict(_as_dict(obj.get("params")).get("item"))
                    if (not attach_tid or p.get("threadId") == attach_tid) and it.get("type") in {"userMessage", "user_message"} and _user_msg_client_id(it) == attach_cid and isinstance(p.get("turnId"), str) and p["turnId"]:
                        attach_turn_id = p["turnId"]
                        break

        for ev in events:
            etype = ev.get("type")
            if etype == "thread.started" and isinstance(ev.get("thread_id"), str) and ev["thread_id"]:
                session_id = ev["thread_id"]
            elif etype == "item.completed" and isinstance(ev.get("item"), dict):
                final_message = _ingest_item(ev["item"], commands, changed_files, errors, preview_limit) or final_message
            elif etype == "turn.completed" and isinstance(ev.get("usage"), dict):
                usage = ev["usage"]
            elif etype in {"turn.failed", "error"}:
                if err := (_extract_error_text(ev.get("error")) or _extract_error_text(ev)):
                    _append_unique(errors, err)
            elif etype in {"attach.session", "attach.turn"}:
                session_id = ev["thread_id"] if isinstance(ev.get("thread_id"), str) and ev["thread_id"] else session_id
                for extra_err in ev.get("errors") or ():
                    if isinstance(extra_err, str):
                        _append_unique(errors, extra_err)
            elif isinstance(ev.get("method"), str):
                method, params = ev["method"], _as_dict(ev.get("params"))
                tid = _extract_thread_id(params)
                if attach_tid is not None and tid is not None and tid != attach_tid:
                    continue
                session_id = session_id or tid
                ev_turn_id = params.get("turnId") or _as_dict(params.get("turn")).get("id")
                turn_matches = (ev_turn_id == attach_turn_id or (ev_turn_id is None and not attach_queued)) if attach_turn_id is not None else not (attach_queued or attach_cid is not None)
                if method == "item/completed" and turn_matches and isinstance(params.get("item"), dict):
                    final_message = _ingest_item(params["item"], commands, changed_files, errors, preview_limit) or final_message
                elif method == "thread/tokenUsage/updated" and turn_matches:
                    usage = _extract_usage(params) or usage
                elif method == "turn/completed" and turn_matches:
                    _apply_turn_terminal_status(_as_dict(params.get("turn")), errors)
                elif method == "error" and not params.get("willRetry", False) and turn_matches:
                    if err := (_extract_error_text(params.get("error")) or _extract_error_text(params)):
                        _append_unique(errors, err)
                elif "id" in ev and method in (APPROVAL_REQUEST_METHODS | USER_INPUT_REQUEST_METHODS) and (turn_matches or attach_status in {"approval_required", "user_input_required"}):
                    _append_unique(errors, _format_interactive_block_message(method, params))
        return ParsedEvents(session_id, commands, changed_files, errors, final_message, usage, len(events))


class DshAdapter:
    name: WorkerId = "dsh"

    def preflight(self, cwd: Path) -> PreflightResult:
        dsh_home = Path(os.environ.get("DSH_HOME", str(Path.home() / ".dsh")))
        auth_hint = (
            "DEEPSEEK_API_KEY set" if os.environ.get("DEEPSEEK_API_KEY")
            else ("headless profile patch present" if (dsh_home / "profiles" / "headless" / "cordis.patch.yml").exists()
                  else ("dsh home directory present" if dsh_home.exists() else "no DEEPSEEK_API_KEY or ~/.dsh credentials detected"))
        )
        return _build_preflight_result(self.name, shutil.which("dsh"), "dsh CLI binary not found in PATH.", cwd, auth_hint)

    def _collect_add_dirs(self, explicit: tuple[Path, ...]) -> list[Path]:
        return list(dict.fromkeys(c.resolve() for c in explicit))

    def _build_common_dsh_cmd(self, req: RunRequest | ResumeRequest, session_id: str | None = None) -> list[str]:
        if req.images:
            raise ValidationError("dsh --profile headless does not support --image attachments. Remove --image or use --worker codex.")
        if (tier := _resolve_requested_service_tier(req.fast, req.ultrafast, req.service_tier)) is not None:
            raise ValidationError(f"dsh --profile headless does not support service_tier={tier!r} (--fast/--ultrafast). Use --worker codex.")
        if req.with_mcp:
            raise ValidationError("dsh --profile headless does not support --with-mcp. Remove --with-mcp or use --worker codex.")
        perm = req.permission_mode or ("read-only" if req.mode == "scout" else "workspace-write")
        if perm not in DSH_PERMISSION_MODES:
            raise ValidationError(f"Unsupported DSH permission mode {perm!r}. Allowed values: {', '.join(sorted(DSH_PERMISSION_MODES))}.")
        if perm == "danger-full-access" and not req.allow_danger:
            raise ValidationError("DSH permission mode 'danger-full-access' is blocked by default. Pass --allow-danger explicitly to opt in.")
        policy = req.approval_policy or "never"
        if policy not in DSH_APPROVAL_POLICIES:
            raise ValidationError(f"Unsupported DSH approval policy {policy!r}. Allowed values: {', '.join(sorted(DSH_APPROVAL_POLICIES))}.")
        cmd = ["dsh", "--profile", "headless", *(["--session-id", session_id] if session_id is not None else []), "--permission-mode", perm, "--approval-policy", policy]
        for extra_dir in self._collect_add_dirs(req.add_dirs):
            cmd.extend(["--add-dir", str(extra_dir)])
        return [*cmd, "--json", "-"]

    def build_run_cmd(self, req: RunRequest) -> list[str]:
        return self._build_common_dsh_cmd(req)

    def build_resume_cmd(self, req: ResumeRequest) -> list[str]:
        return self._build_common_dsh_cmd(req, session_id=_validate_session_id(req.session_id))

    def build_review_cmd(self, req: ReviewRequest) -> list[str] | None:
        return None

    def parse_jsonl(self, lines: Iterable[str], preview_limit: int = OUTPUT_PREVIEW_LIMIT) -> ParsedEvents:
        session_id, commands, changed_files, errors, final_message, usage, event_count = None, [], [], [], "", None, 0
        pending_calls: dict[str, str] = {}
        cmd_keys, path_keys = ("command", "cmd", "commandLine", "CommandLine", "script"), ("path", "file_path", "filePath", "target_file", "Path")

        for ev in _iter_jsonl_dicts(lines):
            event_count += 1
            etype = ev.get("type")
            if etype in {"session", "final"} and isinstance((sid := _first_present(ev, "sessionId", "session_id")), str) and sid:
                session_id = sid
            if etype == "status":
                reason = ev.get("reason")
                if err := _extract_error_text(reason.get("error") if isinstance(reason, dict) and "error" in reason else ev.get("error")):
                    _append_unique(errors, err)
            elif etype == "final":
                final_message = ev["text"] if isinstance(ev.get("text"), str) and ev["text"] else final_message
                reason = ev.get("reason")
                if isinstance(reason, dict) and "error" in reason:
                    if err := _extract_error_text(reason.get("error")):
                        _append_unique(errors, err)
                elif isinstance(reason, str) and reason.lower() not in {"done", "completed", "ok", "success", "stop", "end_turn"} and not final_message:
                    _append_unique(errors, reason)
                usage = ev["usage"] if isinstance(ev.get("usage"), dict) else usage
            elif etype == "command_execution":
                _ingest_item({**ev, "status": ev.get("status", "completed")}, commands, changed_files, errors, preview_limit)
            elif etype in {"tool_call", "tool_use", "tool"}:
                tool_name, call_id = str(_first_present(ev, "toolName", "tool", "name") or "").lower(), str(_first_present(ev, "callId", "toolCallId", "id") or "")
                args_p = _first_present(ev, "arguments", "input", "args")
                cmd_str = _extract_tool_arg(args_p, cmd_keys, allow_raw_str=True) or (ev["command"] if isinstance(ev.get("command"), str) else None)
                if (file_path := _extract_tool_arg(args_p, path_keys)) and (tool_name in FILE_WRITE_TOOL_NAMES or "write" in tool_name or "edit" in tool_name):
                    _append_unique(changed_files, file_path)
                raw_exit = _first_present(ev, "exit_code", "exitCode")
                if cmd_str and (raw_exit is not None or "output" in ev or "result" in ev):
                    commands.append(CommandRecord(cmd_str, _as_int(raw_exit), str(ev.get("status", "completed")), _preview(_first_present(ev, "output", "result") or "", limit=preview_limit)))
                elif cmd_str and (tool_name in SHELL_TOOL_NAMES or "command" in tool_name or not tool_name):
                    if call_id:
                        pending_calls[call_id] = cmd_str
                    else:
                        commands.append(CommandRecord(cmd_str, None, "invoked", ""))
            elif etype == "tool_result":
                call_id = str(_first_present(ev, "callId", "toolCallId", "id") or "")
                cmd_str = (pending_calls.pop(call_id, None) if call_id else None) or (ev["command"] if isinstance(ev.get("command"), str) else None)
                res_p = ev.get("result")
                exit_code = _as_int(_first_present(ev, "exit_code", "exitCode") if _first_present(ev, "exit_code", "exitCode") is not None else _first_present(_as_dict(res_p), "exit_code", "exitCode"))
                out_val = _first_present(ev, "output", "stdout", "content") or (_first_present(res_p, "output", "stdout", "stderr") if isinstance(res_p, dict) else res_p) or ""
                if cmd_str:
                    commands.append(CommandRecord(cmd_str, exit_code, "failed" if ev.get("isError") or (exit_code is not None and exit_code != 0) else str(ev.get("status", "completed")), _preview(out_val, limit=preview_limit)))
                if ev.get("isError") and (err := (_extract_error_text(ev.get("error")) or _preview(out_val, limit=preview_limit))):
                    _append_unique(errors, err)
            elif etype == "item.completed" and isinstance(ev.get("item"), dict):
                final_message = _ingest_item(ev["item"], commands, changed_files, errors, preview_limit) or final_message
            elif etype == "error":
                if err := (_extract_error_text(ev.get("error")) or _extract_error_text(ev)):
                    _append_unique(errors, err)
        commands.extend(CommandRecord(cmd, None, "invoked", "") for cmd in pending_calls.values())
        return ParsedEvents(session_id, commands, changed_files, errors, final_message, usage, event_count)


ADAPTERS: dict[WorkerId, WorkerAdapter] = {"codex": CodexAdapter(), "dsh": DshAdapter()}


def get_adapter(worker: str) -> WorkerAdapter:
    if worker not in ADAPTERS:
        raise ValidationError(f"Unknown worker {worker!r}. Allowed workers: {', '.join(sorted(ADAPTERS))}.")
    return ADAPTERS[worker]  # type: ignore[index]


def collect_dirty_files(cwd: Path | None) -> list[str]:
    if cwd is None or not cwd.exists() or not inspect_git_context(cwd).is_git_repo:
        return []
    _ensure_no_repo_git_filters(cwd)
    files: list[str] = []
    status_res = _run_git(cwd, ["status", "--porcelain", "-z"])
    if status_res.returncode == 0:
        tokens, idx = status_res.stdout.split("\0"), 0
        while idx < len(tokens):
            entry = tokens[idx]
            idx += 1
            if len(entry) >= 4:
                if "R" in entry[:2] or "C" in entry[:2]:
                    idx += 1
                _append_unique(files, entry[3:])
    return files


def _snapshot_dirty_digests(cwd: Path | None, dirty_files: list[str]) -> dict[str, tuple[int, str]]:
    if cwd is None or not cwd.exists() or not dirty_files:
        return {}
    ctx = inspect_git_context(cwd)
    root = ctx.git_root if (ctx.is_git_repo and ctx.git_root is not None) else cwd.resolve()
    snap: dict[str, tuple[int, str]] = {}
    for rel in dirty_files:
        target = root / rel
        try:
            st = os.lstat(target)
            if stat.S_ISLNK(st.st_mode):
                snap[rel] = (-1, os.readlink(target))
            elif stat.S_ISREG(st.st_mode) and st.st_size <= 4 * 1024 * 1024:
                snap[rel] = (st.st_size, hashlib.sha256(target.read_bytes()).hexdigest())
            else:
                snap[rel] = (st.st_size, str(st.st_mtime_ns))
        except OSError:
            snap[rel] = (-2, "missing")
    return snap


def collect_git_diff_files(cwd: Path | None, base: str | None = None) -> list[str]:
    validated_base = _validate_git_ref_arg(base, "--base")
    if cwd is None or not cwd.exists() or not inspect_git_context(cwd).is_git_repo:
        return []
    _ensure_no_repo_git_filters(cwd)
    files: list[str] = []
    if validated_base:
        diff_res = _run_git(cwd, ["diff", "--no-ext-diff", "--no-textconv", "--name-only", "--end-of-options", f"{validated_base}..HEAD", "--"])
        if diff_res.returncode == 0:
            for line in diff_res.stdout.splitlines():
                _append_unique(files, line.strip())
    for dirty_path in collect_dirty_files(cwd):
        _append_unique(files, dirty_path)
    return files


def create_worktree(repo: Path, task: str, base: str = "HEAD", worktree_dir: Path | None = None) -> dict[str, Any]:
    if not SLUG_PATTERN.match(task):
        raise ValidationError(f"Invalid task slug {task!r}. Must match {SLUG_PATTERN.pattern}.")
    validated_base = _validate_git_ref_arg(base, "--base")
    assert validated_base is not None
    ctx = inspect_git_context(repo)
    if not ctx.is_git_repo or ctx.git_root is None:
        raise ValidationError(f"Repository path is not a git repository: {repo}")
    repo_root = ctx.git_root
    _ensure_no_repo_git_filters(repo_root)
    base_res = _run_git(repo_root, ["rev-parse", "--verify", "--end-of-options", f"{validated_base}^{{commit}}"])
    if base_res.returncode != 0:
        raise ValidationError(f"Cannot resolve base ref {base!r}: {base_res.stderr.strip()}")
    base_sha = base_res.stdout.strip()
    target_dir = worktree_dir.resolve() if worktree_dir is not None else (repo_root.parent / ".worktrees" / repo_root.name / task).resolve()
    if target_dir.exists() or target_dir.is_symlink():
        raise ValidationError(f"Worktree path already exists: {target_dir}")
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    branch = f"codex-use/{task}"
    add_res = _run_git(repo_root, ["worktree", "add", "-b", branch, str(target_dir), base_sha], timeout=30.0)
    if add_res.returncode != 0:
        raise DriverRuntimeError(f"git worktree add failed: {(add_res.stderr or add_res.stdout).strip()}")
    clear_git_context_cache()
    ensure_local_git_exclude(repo_root)
    return {
        "ok": True, "repo": str(repo_root), "worktree": str(target_dir), "branch": branch,
        "base_ref": validated_base, "base_sha": base_sha, "lock_file": str(resolve_ship_lock_path(target_dir)),
    }


def _clean_safe_disposables(wt_resolved: Path) -> list[str]:
    _ensure_no_repo_git_filters(wt_resolved)
    status_res = _run_git(wt_resolved, ["status", "--porcelain", "-z", "-uall", "--ignored=matching"])
    if status_res.returncode != 0:
        return []
    targets: list[Path] = []
    seen: set[Path] = set()
    for entry in (tok for tok in status_res.stdout.split("\0") if tok):
        if len(entry) < 4 or entry[:2] not in {"??", "!!"}:
            return []
        rel = entry[3:].rstrip("/")
        rel_path = Path(rel)
        if not rel or rel_path.is_absolute() or ".." in rel_path.parts:
            return []
        parts = rel_path.parts
        safe_idx = next((idx for idx, part in enumerate(parts) if part in SAFE_DISPOSABLE_NAMES), None)
        if safe_idx is None:
            return []
        cur = wt_resolved
        for part in parts[:safe_idx]:
            cur = cur / part
            if cur.is_symlink():
                return []
        candidate = cur / parts[safe_idx]
        if candidate == wt_resolved:
            return []
        if candidate not in seen:
            seen.add(candidate)
            targets.append(candidate)
    cleaned: list[str] = []
    for target in targets:
        if target.is_symlink() or (target.exists() and not target.is_dir()):
            target.unlink()
        elif target.is_dir():
            shutil.rmtree(target)
        else:
            continue
        cleaned.append(str(target.relative_to(wt_resolved)))
        parent = target.parent
        while parent != wt_resolved and parent.is_relative_to(wt_resolved):
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
    return cleaned


def remove_worktree(
    repo: Path, worktree: Path, force: bool = False, delete_branch: bool = False, archive_tag: str | None = None
) -> dict[str, Any]:
    ctx = inspect_git_context(repo)
    if not ctx.is_git_repo or ctx.git_root is None:
        raise ValidationError(f"Repository path is not a git repository: {repo}")
    repo_root = ctx.git_root
    if worktree.is_symlink():
        raise ValidationError(f"Worktree path must not be a symlink: {worktree}")
    wt_resolved = worktree.resolve()
    if not wt_resolved.exists():
        raise ValidationError(f"Worktree path does not exist: {wt_resolved}")
    wt_ctx = inspect_git_context(wt_resolved)
    if wt_resolved == repo_root or not wt_ctx.is_linked_worktree or wt_ctx.git_root != wt_resolved or wt_ctx.git_common_dir != ctx.git_common_dir:
        raise ValidationError(f"Path is not a linked worktree of {repo_root}: {wt_resolved}")

    branch_res = _run_git(wt_resolved, ["rev-parse", "--abbrev-ref", "HEAD"])
    cand = branch_res.stdout.strip() if branch_res.returncode == 0 else ""
    branch_name = cand if (cand and cand != "HEAD") else None
    resolved_archive_tag, head_sha = None, None
    if archive_tag is not None:
        raw_tag = _validate_git_ref_arg(archive_tag, "--archive-tag")
        assert raw_tag is not None
        slug = branch_name[len("codex-use/") :] if (branch_name and branch_name.startswith("codex-use/")) else (branch_name or wt_resolved.name)
        resolved_archive_tag = _validate_git_ref_arg(f"archive/{slug}" if raw_tag == "auto" else raw_tag, "--archive-tag")
        assert resolved_archive_tag is not None
        if _run_git(repo_root, ["check-ref-format", f"refs/tags/{resolved_archive_tag}"]).returncode != 0:
            raise ValidationError(f"Invalid --archive-tag {resolved_archive_tag!r}.")
        head_res = _run_git(wt_resolved, ["rev-parse", "--verify", "HEAD"])
        head_sha = head_res.stdout.strip() if head_res.returncode == 0 else None
        if not head_sha:
            raise DriverRuntimeError(f"Cannot resolve worktree HEAD for --archive-tag: {(head_res.stderr or head_res.stdout).strip()}")

    _ensure_no_repo_git_filters(repo_root)
    cleaned_caches: list[str] = []
    with acquire_ship_lock(wt_resolved, "remove"):
        if not force:
            cleaned_caches = _clean_safe_disposables(wt_resolved)
        if resolved_archive_tag is not None:
            assert head_sha is not None
            tag_res = _run_git(repo_root, ["tag", "--", resolved_archive_tag, head_sha])
            if tag_res.returncode != 0:
                raise DriverRuntimeError(f"git tag {resolved_archive_tag!r} failed: {(tag_res.stderr or tag_res.stdout).strip()}")
        rem_res = _run_git(repo_root, ["worktree", "remove", *(["--force"] if force else []), "--", str(wt_resolved)], timeout=30.0)
        if rem_res.returncode != 0:
            if resolved_archive_tag is not None:
                _run_git(repo_root, ["tag", "-d", "--", resolved_archive_tag])
            raise DriverRuntimeError(f"git worktree remove failed: {(rem_res.stderr or rem_res.stdout).strip()}")
    clear_git_context_cache()

    parent, grandparent = wt_resolved.parent, wt_resolved.parent.parent
    for prune_cand in ((parent, grandparent) if grandparent.name == ".worktrees" else ((parent,) if parent.name == ".worktrees" else ())):
        try:
            prune_cand.rmdir()
        except OSError:
            break

    branch_deleted = bool(
        (delete_branch or resolved_archive_tag is not None) and branch_name and not branch_name.startswith("-")
        and _run_git(repo_root, ["branch", "-D" if (force or resolved_archive_tag is not None) else "-d", "--", branch_name]).returncode == 0
    )
    return {
        "ok": True, "repo": str(repo_root), "removed": str(wt_resolved), "branch": branch_name,
        "branch_deleted": branch_deleted, "cleaned_caches": cleaned_caches,
        **({"archive_tag": resolved_archive_tag} if resolved_archive_tag is not None else {}),
    }


def _read_prompt(prompt_file: str | None, prompt_text: str | None, required: bool) -> str | None:
    if prompt_file is not None and prompt_text is not None:
        raise ValidationError("Provide either --prompt-file or --prompt, not both.")
    content = prompt_text
    if prompt_file is not None:
        if prompt_file == "-":
            content = sys.stdin.read()
        else:
            path = Path(prompt_file)
            if not path.is_file():
                raise ValidationError(f"Prompt file does not exist: {path}")
            content = path.read_text(encoding="utf-8")
    if content is None:
        if required:
            raise ValidationError("A prompt is required via --prompt-file <path|-> or --prompt <text>.")
        return None
    if not content.strip():
        raise ValidationError("Prompt content must not be empty.")
    return content


def _prepare_log_path(log_dir: Path | None, worker: WorkerId, mode: RunMode) -> Path:
    uid = os.getuid() if hasattr(os, "getuid") else 0
    base_dir = _ensure_private_dir(log_dir) if log_dir is not None else _ensure_private_dir(Path(tempfile.gettempdir()), f"codex-use-logs-{uid}")
    return base_dir / f"{worker}-{mode}-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-{os.getpid()}-{os.urandom(4).hex()}.jsonl"


def _serialize_audit_summary(summary: AuditSummary, full_output: bool) -> dict[str, Any]:
    data = dataclasses.asdict(summary)
    if data.get("status") is None:
        data.pop("status", None)
    if not full_output:
        if not data.get("pre_existing_dirty_files"):
            data.pop("pre_existing_dirty_files", None)
        for entry in data["commands"]:
            if entry.get("exit_code") == 0 and entry.get("output_preview") == "":
                entry.pop("output_preview", None)
    return data


def _format_interactive_block_message(method: str, params: dict[str, Any]) -> str:
    prefix = "user_input_required" if method in USER_INPUT_REQUEST_METHODS else "approval_required"
    details = [method]
    for label, val in (("command", params.get("command")), ("reason", _first_present(params, "reason", "message", "title"))):
        if isinstance(val, str) and val.strip():
            details.append(f"{label}={_preview(val, limit=80)}")
    questions = params.get("questions")
    if isinstance(questions, list) and questions and isinstance(questions[0], dict) and isinstance(questions[0].get("question"), str):
        details.append(f"question={_preview(questions[0]['question'], limit=80)}")
    return f"{prefix}: Live TUI session is waiting for terminal interaction ({', '.join(details)})."


def _xor_mask(payload: bytes, mask: bytes) -> bytes:
    if not (length := len(payload)):
        return b""
    return (int.from_bytes(payload, "big") ^ int.from_bytes((mask * (length // 4 + 1))[:length], "big")).to_bytes(length, "big")


def _resolve_codex_home() -> Path:
    raw = os.environ.get("CODEX_HOME")
    return Path(raw).expanduser() if (raw and raw.strip()) else (Path.home() / ".codex")


def _is_loopback_ws_host(hostname: str) -> bool:
    lowered = hostname.strip().lower()
    if lowered == "localhost":
        return True
    try:
        return ipaddress.ip_address(lowered).is_loopback
    except ValueError:
        return False


def _parse_daemon_url(raw_url: str, allow_wss: bool, label: str, bearer_token: str | None) -> DaemonEndpoint:
    _validate_visible_ascii(raw_url, label)
    if raw_url.startswith("unix://"):
        raw_sock = raw_url[len("unix://") :]
        if not raw_sock.startswith("/"):
            raise ValidationError(f"Invalid {label} unix endpoint {raw_url!r}. Expected 'unix:///absolute/path'.")
        return DaemonEndpoint("unix", raw_sock, "localhost", "/rpc", bearer_token=bearer_token, is_custom_remote=True)
    parsed = urllib.parse.urlsplit(raw_url)
    if parsed.scheme not in ({"ws", "wss"} if allow_wss else {"ws"}) or not parsed.hostname:
        raise ValidationError(f"Unsupported {label} {raw_url!r}.")
    if parsed.scheme == "ws" and not _is_loopback_ws_host(parsed.hostname):
        raise ValidationError(f"Cleartext ws:// endpoint {raw_url!r} in {label} requires a loopback host; use wss://.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValidationError(f"Invalid port in {label} {raw_url!r}.") from exc
    default_port = 443 if parsed.scheme == "wss" else 80
    resolved_port = port if port is not None else default_port
    host_only = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
    host_header = _validate_visible_ascii(host_only if resolved_port == default_port else f"{host_only}:{resolved_port}", f"{label} Host header")
    ws_path = parsed.path or "/rpc"
    if not ws_path.startswith("/"):
        raise ValidationError(f"Invalid path in {label} {raw_url!r}: must start with '/'.")
    ws_path = _validate_visible_ascii(f"{ws_path}?{parsed.query}" if parsed.query else ws_path, f"{label} request path")
    return DaemonEndpoint("tls" if parsed.scheme == "wss" else "tcp", parsed.hostname, host_header, ws_path, resolved_port, bearer_token, True)


def resolve_daemon_endpoint(
    remote: str | None = None, remote_auth_token_env: str | None = None, codex_home: Path | None = None
) -> DaemonEndpoint:
    bearer_token: str | None = None
    if remote_auth_token_env:
        raw_token = os.environ.get(remote_auth_token_env, "")
        if not raw_token or not raw_token.strip():
            raise ValidationError(f"Environment variable {remote_auth_token_env!r} for --remote-auth-token-env is empty or unset.")
        bearer_token = _validate_visible_ascii(raw_token, f"--remote-auth-token-env ({remote_auth_token_env})")
    home = codex_home if codex_home is not None else _resolve_codex_home()
    default_sock = home / "app-server-control" / "app-server-control.sock"
    if remote is None and (env_ws := os.environ.get("CODEX_APP_SERVER_WS_URL", "")).strip():
        return _parse_daemon_url(env_ws, allow_wss=False, label="CODEX_APP_SERVER_WS_URL", bearer_token=bearer_token)
    if remote is None or remote == "unix://":
        sock = default_sock
        if not sock.exists() and (binary := _resolve_codex_binary()[0]):
            res = _run_subproc([binary, "app-server", "daemon", "version"], timeout=3.0)
            if res.returncode == 0 and (first := (res.stdout or "").strip().splitlines()):
                with contextlib.suppress(json.JSONDecodeError):
                    data = json.loads(first[0])
                    if isinstance(data, dict) and data.get("status") == "running" and isinstance(data.get("socketPath"), str) and data["socketPath"]:
                        sock = Path(data["socketPath"])
        return DaemonEndpoint("unix", str(sock), "localhost", "/rpc", bearer_token=bearer_token, is_custom_remote=False)
    return _parse_daemon_url(remote, allow_wss=True, label="--remote", bearer_token=bearer_token)


def _connect_daemon_rpc(
    endpoint: DaemonEndpoint, connect_timeout: float, auto_start: bool,
    remote: str | None = None, remote_auth_token_env: str | None = None, codex_home: Path | None = None,
) -> tuple[AppServerRpcClient, DaemonEndpoint]:
    try:
        return AppServerRpcClient(endpoint, connect_timeout=connect_timeout), endpoint
    except DaemonOfflineError:
        home = codex_home if codex_home is not None else _resolve_codex_home()
        can_start = auto_start and endpoint.transport == "unix" and not endpoint.is_custom_remote and Path(endpoint.address) == (home / "app-server-control" / "app-server-control.sock")
        binary = _resolve_codex_binary()[0] if can_start else None
        extra = {"CODEX_HOME": str(codex_home)} if codex_home is not None else None
        if not binary or _run_subproc([binary, "app-server", "daemon", "start"], timeout=5.0, extra_env=extra, strip_names=(remote_auth_token_env,)).returncode != 0:
            raise
    resolved = resolve_daemon_endpoint(remote=remote, remote_auth_token_env=remote_auth_token_env, codex_home=codex_home)
    if resolved.transport == "unix" and not Path(resolved.address).exists():
        wait_until = time.monotonic() + 0.25
        while time.monotonic() < wait_until and not Path(resolved.address).exists():
            time.sleep(0.02)
            resolved = resolve_daemon_endpoint(remote=remote, remote_auth_token_env=remote_auth_token_env, codex_home=codex_home)
    return AppServerRpcClient(resolved, connect_timeout=connect_timeout), resolved


class Rfc6455Client:
    def __init__(self, endpoint: DaemonEndpoint, connect_timeout: float = 5.0) -> None:
        _validate_visible_ascii(endpoint.ws_path, "WebSocket path")
        if not endpoint.ws_path.startswith("/"):
            raise ValidationError("WebSocket path must start with '/'.")
        _validate_visible_ascii(endpoint.host_header, "WebSocket Host header")
        if endpoint.bearer_token is not None:
            _validate_visible_ascii(endpoint.bearer_token, "Bearer token")
        self.endpoint = endpoint
        self.sock = self._connect_socket(endpoint, connect_timeout)
        self.selector = selectors.DefaultSelector()
        self._rx_buf, self._closed, self.max_outbound_frame_bytes = bytearray(), False, DEFAULT_MAX_WS_FRAME_BYTES
        try:
            self.sock.setblocking(False)
            self.selector.register(self.sock, selectors.EVENT_READ)
            self._perform_handshake(time.monotonic() + connect_timeout)
        except Exception:
            self.close()
            raise

    @staticmethod
    def _connect_socket(endpoint: DaemonEndpoint, timeout: float) -> socket.socket:
        if endpoint.transport == "unix":
            if not hasattr(socket, "AF_UNIX"):
                raise DaemonOfflineError("AF_UNIX unavailable; pass --remote wss://host:port.", endpoint.display())
            sock_path = Path(endpoint.address)
            if not sock_path.exists():
                raise DaemonOfflineError(f"Codex daemon control socket not found at {sock_path}.", endpoint.display())
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(timeout)
            try:
                s.connect(os.path.realpath(str(sock_path)))
                return s
            except OSError as exc:
                s.close()
                raise DaemonOfflineError(f"Cannot connect to Codex daemon socket {sock_path}: {exc}", endpoint.display()) from exc
        assert endpoint.port is not None
        try:
            s = socket.create_connection((endpoint.address, endpoint.port), timeout=timeout)
        except OSError as exc:
            raise DaemonOfflineError(f"Cannot connect to remote Codex app-server {endpoint.display()}: {exc}", endpoint.display()) from exc
        if endpoint.transport == "tls":
            try:
                return ssl.create_default_context().wrap_socket(s, server_hostname=endpoint.address)
            except OSError as exc:
                s.close()
                raise DaemonOfflineError(f"TLS handshake failed for {endpoint.display()}: {exc}", endpoint.display()) from exc
        return s

    def _perform_handshake(self, deadline: float) -> None:
        sec_key = base64.b64encode(os.urandom(16)).decode("ascii")
        expected_accept = base64.b64encode(hashlib.sha1((sec_key + WS_GUID).encode("ascii")).digest()).decode("ascii")
        headers = [
            f"GET {self.endpoint.ws_path} HTTP/1.1", f"Host: {self.endpoint.host_header}",
            "Upgrade: websocket", "Connection: Upgrade", f"Sec-WebSocket-Key: {sec_key}", "Sec-WebSocket-Version: 13",
            *([f"Authorization: Bearer {self.endpoint.bearer_token}"] if self.endpoint.bearer_token else []),
        ]
        self._write_all(("\r\n".join(headers) + "\r\n\r\n").encode("ascii"), deadline)
        while b"\r\n\r\n" not in self._rx_buf:
            if len(self._rx_buf) > MAX_WS_HANDSHAKE_BYTES:
                raise DriverRuntimeError("WebSocket HTTP upgrade header exceeded 64 KiB.")
            self._fill_rx_once(deadline)
        header_end = self._rx_buf.index(b"\r\n\r\n")
        lines = bytes(self._rx_buf[:header_end]).decode("iso-8859-1", errors="replace").split("\r\n")
        del self._rx_buf[: header_end + 4]
        parts = (lines[0] if lines else "").split(" ", 2)
        if len(parts) < 2 or not parts[0].startswith("HTTP/1.1") or parts[1] != "101":
            raise DriverRuntimeError(f"WebSocket upgrade rejected by daemon: {lines[0] if lines else ''!r}")
        hdrs: dict[str, list[str]] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                hdrs.setdefault(k.strip().lower(), []).append(v.strip())
        if [v.lower() for v in hdrs.get("upgrade", [])] != ["websocket"]:
            raise DriverRuntimeError("WebSocket upgrade missing valid 'Upgrade: websocket' header.")
        if "upgrade" not in {tok.strip().lower() for v in hdrs.get("connection", []) for tok in v.split(",")}:
            raise DriverRuntimeError("WebSocket upgrade missing 'Connection: Upgrade' header.")
        accept_vals = hdrs.get("sec-websocket-accept", [])
        if len(accept_vals) != 1 or accept_vals[0] != expected_accept:
            raise DriverRuntimeError("WebSocket Sec-WebSocket-Accept missing or mismatched during handshake.")
        if max_vals := hdrs.get("x-codex-websocket-max-unfragmented-message-bytes", []):
            with contextlib.suppress(ValueError):
                if (parsed_max := int(max_vals[-1])) >= 1024:
                    self.max_outbound_frame_bytes = parsed_max

    def _wait_io(self, event_mask: int, deadline: float) -> None:
        if (remaining := deadline - time.monotonic()) <= 0:
            raise TimeoutError("Timed out waiting on Codex app-server WebSocket.")
        self.selector.modify(self.sock, event_mask)
        try:
            ready = self.selector.select(remaining)
        finally:
            if not self._closed:
                with contextlib.suppress(OSError, KeyError, ValueError):
                    self.selector.modify(self.sock, selectors.EVENT_READ)
        if not ready:
            raise TimeoutError("Timed out waiting on Codex app-server WebSocket.")

    def _write_all(self, data: bytes, deadline: float) -> None:
        view, sent_total = memoryview(data), 0
        while sent_total < len(data):
            try:
                if (sent := self.sock.send(view[sent_total:])) == 0:
                    raise WebSocketClosedError("WebSocket closed while sending frame.")
                sent_total += sent
            except (BlockingIOError, ssl.SSLWantWriteError):
                self._wait_io(selectors.EVENT_WRITE, deadline)
            except ssl.SSLWantReadError:
                self._wait_io(selectors.EVENT_READ, deadline)
            except OSError as exc:
                raise WebSocketClosedError(f"WebSocket write failed: {exc}") from exc

    def _fill_rx_once(self, deadline: float) -> None:
        while True:
            try:
                if not (chunk := self.sock.recv(65536)):
                    raise WebSocketClosedError("Codex app-server closed the WebSocket connection.")
                self._rx_buf.extend(chunk)
                while isinstance(self.sock, ssl.SSLSocket) and self.sock.pending() > 0:
                    if not (extra := self.sock.recv(65536)):
                        break
                    self._rx_buf.extend(extra)
                return
            except (BlockingIOError, ssl.SSLWantReadError):
                self._wait_io(selectors.EVENT_READ, deadline)
            except ssl.SSLWantWriteError:
                self._wait_io(selectors.EVENT_WRITE, deadline)
            except OSError as exc:
                raise WebSocketClosedError(f"WebSocket read failed: {exc}") from exc

    def _encode_frame(self, opcode: int, payload: bytes) -> bytes:
        length = len(payload)
        if opcode == 0x1 and length > self.max_outbound_frame_bytes:
            raise ValidationError(f"Outbound JSON-RPC message ({length} bytes) exceeds daemon frame limit ({self.max_outbound_frame_bytes} bytes).")
        mask, b0 = os.urandom(4), 0x80 | (opcode & 0x0F)
        ext = bytes([b0, 0x80 | length]) if length < 126 else (bytes([b0, 0x80 | 126]) + struct.pack(">H", length) if length < 65536 else bytes([b0, 0x80 | 127]) + struct.pack(">Q", length))
        return ext + mask + _xor_mask(payload, mask)

    def send_frame(self, opcode: int, payload: bytes, deadline: float) -> None:
        self._write_all(self._encode_frame(opcode, payload), deadline)

    def send_frames(self, frames: list[tuple[int, bytes]], deadline: float) -> None:
        if frames:
            self._write_all(b"".join(self._encode_frame(op, pl) for op, pl in frames), deadline)

    def _try_extract_frame(self) -> tuple[bool, int, bytes] | None:
        buf_len = len(self._rx_buf)
        if buf_len < 2:
            return None
        b0, b1 = self._rx_buf[0], self._rx_buf[1]
        fin, opcode, masked, length, offset = bool(b0 & 0x80), b0 & 0x0F, bool(b1 & 0x80), b1 & 0x7F, 2
        if length in (126, 127):
            fmt, need = (">H", 4) if length == 126 else (">Q", 10)
            if buf_len < need:
                return None
            length, offset = struct.unpack(fmt, self._rx_buf[2:need])[0], need
        if length > MAX_INBOUND_WS_MESSAGE_BYTES:
            raise DriverRuntimeError(f"Inbound WebSocket frame ({length} bytes) exceeds safety limit.")
        mask_len = 4 if masked else 0
        total = offset + mask_len + length
        if buf_len < total:
            return None
        mask_bytes, payload = (bytes(self._rx_buf[offset : offset + 4]) if masked else b""), bytes(self._rx_buf[offset + mask_len : total])
        del self._rx_buf[:total]
        return fin, opcode, (_xor_mask(payload, mask_bytes) if masked else payload)

    def recv_text(self, deadline: float) -> str:
        fragments: list[bytes] = []
        total_bytes, expecting_cont = 0, False
        while True:
            if (frame := self._try_extract_frame()) is None:
                self._fill_rx_once(deadline)
                continue
            fin, opcode, payload = frame
            if opcode == 0x9:
                self.send_frame(0xA, payload[:125], min(deadline, time.monotonic() + 2.0))
            elif opcode == 0xA:
                continue
            elif opcode == 0x8:
                with contextlib.suppress(Exception):
                    self.send_frame(0x8, b"", time.monotonic() + 1.0)
                raise WebSocketClosedError("Codex app-server closed the WebSocket session.")
            elif opcode in {0x0, 0x1}:
                if (opcode == 0x1) == expecting_cont:
                    raise DriverRuntimeError("Unexpected WebSocket fragmentation sequence.")
                fragments.append(payload)
                total_bytes += len(payload)
                if total_bytes > MAX_INBOUND_WS_MESSAGE_BYTES:
                    raise DriverRuntimeError("Fragmented WebSocket message exceeded safety limit.")
                if fin:
                    return b"".join(fragments).decode("utf-8", errors="replace")
                expecting_cont = True
            else:
                raise DriverRuntimeError(f"Unsupported WebSocket frame opcode: {opcode:#x}")

    def wait_readable(self, timeout: float) -> bool:
        return True if self._rx_buf else (False if timeout <= 0 else bool(self.selector.select(timeout)))

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        with contextlib.suppress(Exception):
            self.send_frame(0x8, b"", time.monotonic() + 0.5)
        for fn in (lambda: self.selector.unregister(self.sock), self.selector.close, self.sock.close):
            with contextlib.suppress(Exception):
                fn()


class AppServerRpcClient:
    def __init__(self, endpoint: DaemonEndpoint, connect_timeout: float = 5.0) -> None:
        self.ws = Rfc6455Client(endpoint, connect_timeout=connect_timeout)
        self._next_id = 1
        self._pending: deque[dict[str, Any]] = deque()
        self._log_sink: Callable[[dict[str, Any]], None] | None = None

    def set_log_sink(self, sink: Callable[[dict[str, Any]], None] | None) -> None:
        self._log_sink = sink
        if sink is not None:
            for buffered in self._pending:
                sink(buffered)

    def send_notification(self, method: str, params: dict[str, Any] | None, deadline: float) -> None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {})}
        self.ws.send_frame(0x1, json.dumps(payload, ensure_ascii=False).encode("utf-8"), deadline)

    def request_batch(self, calls: list[tuple[str, dict[str, Any]]], deadline: float) -> list[dict[str, Any] | JsonRpcError]:
        if not calls:
            return []
        id_to_slot: dict[int, tuple[int, str]] = {}
        outbound: list[tuple[int, bytes]] = []
        for idx, (method, params) in enumerate(calls):
            req_id = self._next_id
            self._next_id += 1
            id_to_slot[req_id] = (idx, method)
            outbound.append((0x1, json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}, ensure_ascii=False).encode("utf-8")))
        self.ws.send_frames(outbound, deadline)
        results: list[dict[str, Any] | JsonRpcError | None] = [None] * len(calls)
        remaining = len(calls)
        while remaining > 0:
            try:
                msg = json.loads(self.ws.recv_text(deadline))
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict):
                continue
            msg_id = _as_int(msg.get("id"))
            if msg_id is not None and msg_id in id_to_slot and "method" not in msg and ("result" in msg or "error" in msg):
                idx, method = id_to_slot.pop(msg_id)
                if "error" in msg:
                    err = _as_dict(msg.get("error"))
                    results[idx] = JsonRpcError(method, _as_int(err.get("code")), str(err.get("message") or msg.get("error")), err.get("data"))
                else:
                    res = msg.get("result")
                    results[idx] = res if isinstance(res, dict) else {"value": res}
                remaining -= 1
            else:
                if self._log_sink is not None:
                    self._log_sink(msg)
                self._pending.append(msg)
        return [r for r in results if r is not None]

    def request(self, method: str, params: dict[str, Any] | None, deadline: float) -> dict[str, Any]:
        outcome = self.request_batch([(method, params or {})], deadline=deadline)[0]
        if isinstance(outcome, JsonRpcError):
            raise outcome
        return outcome

    def initialize(self, deadline: float) -> dict[str, Any]:
        res = self.request("initialize", {"clientInfo": {"name": NON_ORIGINATING_CLIENT_NAME, "title": "codex-use", "version": "0.1.0"}, "capabilities": {"experimentalApi": True, "optOutNotificationMethods": list(OPT_OUT_NOTIFICATION_METHODS)}}, deadline=deadline)
        self.send_notification("initialized", None, deadline=deadline)
        return res

    def next_message(self, deadline: float) -> dict[str, Any]:
        if self._pending:
            return self._pending.popleft()
        while True:
            with contextlib.suppress(json.JSONDecodeError):
                if isinstance((msg := json.loads(self.ws.recv_text(deadline))), dict):
                    if self._log_sink is not None:
                        self._log_sink(msg)
                    return msg

    def has_pending(self) -> bool:
        return bool(self._pending)

    def wait_readable(self, timeout: float) -> bool:
        return True if self._pending else self.ws.wait_readable(timeout)

    def quiet_request(self, method: str, params: dict[str, Any]) -> None:
        with contextlib.suppress(Exception):
            self.request(method, params, deadline=time.monotonic() + 2.0)

    def close(self) -> None:
        self.ws.close()


def _parse_loaded_tui_thread(thread_obj: dict[str, Any], inspect_local_git: bool = True) -> LoadedTuiThread | None:
    tid, raw_cwd = thread_obj.get("id"), thread_obj.get("cwd")
    if not isinstance(tid, str) or not tid or not isinstance(raw_cwd, str) or not raw_cwd:
        return None
    status_raw = thread_obj.get("status")
    status_type = str(status_raw.get("type") or "unknown") if isinstance(status_raw, dict) else (status_raw if isinstance(status_raw, str) else "unknown")
    if status_type == "notLoaded":
        return None
    flags = tuple(str(x) for x in status_raw["activeFlags"] if isinstance(x, str)) if (isinstance(status_raw, dict) and isinstance(status_raw.get("activeFlags"), list)) else ()
    if inspect_local_git:
        cwd_path = Path(raw_cwd)
        resolved_cwd = str(cwd_path.resolve()) if cwd_path.exists() else os.path.realpath(raw_cwd)
        git_ctx = inspect_git_context(Path(resolved_cwd))
        git_root = str(git_ctx.git_root) if git_ctx.is_git_repo and git_ctx.git_root else None
    else:
        resolved_cwd, git_root = os.path.normpath(raw_cwd), None
    raw_src = thread_obj.get("source")
    source = raw_src if isinstance(raw_src, str) and raw_src else (f"custom:{raw_src['custom']}" if isinstance(raw_src, dict) and isinstance(raw_src.get("custom"), str) else ("subAgent" if isinstance(raw_src, dict) and "subAgent" in raw_src else "unknown"))
    raw_name = thread_obj.get("name")
    title = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else _preview(thread_obj.get("preview") or "", limit=80)
    return LoadedTuiThread(
        tid, title, raw_cwd, resolved_cwd, git_root, status_type, flags,
        thread_obj.get("model") if isinstance(thread_obj.get("model"), str) else None,
        thread_obj.get("originator") if isinstance(thread_obj.get("originator"), str) else None, source,
        thread_obj["updatedAt"] if isinstance(thread_obj.get("updatedAt"), int) else 0,
        thread_obj["createdAt"] if isinstance(thread_obj.get("createdAt"), int) else 0,
    )


def _thread_matches_target_cwd(
    thread: LoadedTuiThread, target_resolved: Path, target_git_root: Path | None, allow_realpath_fallback: bool = True
) -> bool:
    return (
        Path(thread.resolved_cwd) == target_resolved or os.path.normpath(thread.cwd) == str(target_resolved)
        or (allow_realpath_fallback and os.path.realpath(thread.cwd) == str(target_resolved))
        or (target_git_root is not None and thread.git_root == str(target_git_root))
    )


def _is_writer_lock_held(lock_path: Path, locks_dir: Path | None = None) -> bool:
    if fcntl is None or lock_path.is_symlink():
        return False
    if locks_dir is not None:
        try:
            if locks_dir.is_symlink() or lock_path.parent.resolve() != locks_dir.resolve():
                return False
        except OSError:
            return False
    nofollow, fd = getattr(os, "O_NOFOLLOW", 0), None
    for open_flags in (os.O_RDONLY | nofollow, os.O_RDWR | nofollow):
        with contextlib.suppress(OSError):
            fd = os.open(str(lock_path), open_flags)
            break
    if fd is None:
        return False
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        except OSError:
            return False
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)


def _lookup_thread_cwd_from_codex_home(
    codex_home: Path, thread_id: str, rpc: AppServerRpcClient | None = None, deadline: float | None = None
) -> str | None:
    if not SLUG_PATTERN.match(thread_id):
        return None
    if rpc is not None and deadline is not None:
        with contextlib.suppress(Exception):
            read_res = rpc.request("thread/read", {"threadId": thread_id, "includeTurns": False}, deadline=min(deadline, time.monotonic() + 2.0))
            th = read_res.get("thread") if isinstance(read_res.get("thread"), dict) else read_res
            if isinstance(th, dict) and isinstance(th.get("cwd"), str) and th["cwd"]:
                return th["cwd"]

    def _db_key(p: Path) -> tuple[int, float]:
        m = re.search(r"(\d+)", p.stem)
        num = int(m.group(1)) if m else -1
        try:
            return (num, p.stat().st_mtime)
        except OSError:
            return (num, 0.0)

    for db_path in sorted(codex_home.glob("state*.sqlite"), key=_db_key, reverse=True):
        if db_path.is_symlink():
            continue
        with contextlib.suppress(sqlite3.Error, OSError):
            with contextlib.closing(sqlite3.connect(f"file:{urllib.parse.quote(str(db_path.resolve()))}?mode=ro", uri=True, timeout=0.5)) as con:
                row = con.execute("SELECT cwd FROM threads WHERE id = ? LIMIT 1", (thread_id,)).fetchone()
                if row and isinstance(row[0], str) and row[0]:
                    return row[0]

    sessions_dir = codex_home / "sessions"
    if sessions_dir.is_dir() and not sessions_dir.is_symlink():
        for rollout in sessions_dir.rglob(f"*{glob.escape(thread_id)}.jsonl"):
            if rollout.is_symlink():
                continue
            with contextlib.suppress(OSError, json.JSONDecodeError):
                with rollout.open("r", encoding="utf-8", errors="replace") as f:
                    first_line = f.readline().strip()
                if first_line and isinstance((meta := json.loads(first_line)), dict):
                    if isinstance((cwd_val := _as_dict(meta.get("payload")).get("cwd") or meta.get("cwd")), str):
                        return cwd_val
    return None


def _find_conflicting_writer_locks(
    codex_home: Path, target_cwd: Path | None, session_id: str | None, excluded_ids: set[str],
    rpc: AppServerRpcClient | None = None, deadline: float | None = None, inspect_local_git: bool = True,
) -> list[str]:
    if session_id is not None:
        session_id = _validate_session_id(session_id)
    locks_dir = codex_home / "thread-writer-locks"
    if not locks_dir.is_dir() or locks_dir.is_symlink():
        return []
    if session_id:
        return [] if session_id in excluded_ids else ([session_id] if _is_writer_lock_held(locks_dir / f"{session_id}.lock", locks_dir) else [])
    held_ids = [lf.stem for lf in sorted(locks_dir.glob("*.lock")) if not lf.name.startswith(".") and SLUG_PATTERN.match(lf.stem) and lf.stem not in excluded_ids and _is_writer_lock_held(lf, locks_dir)]
    if not held_ids or target_cwd is None:
        return held_ids
    target_resolved = target_cwd.resolve()
    git_ctx = inspect_git_context(target_resolved)
    target_git_root = git_ctx.git_root if git_ctx.is_git_repo else None
    matched: list[str] = []
    for tid in held_ids:
        if not (locked_cwd := _lookup_thread_cwd_from_codex_home(codex_home, tid, rpc=rpc, deadline=deadline)):
            continue
        if not inspect_local_git:
            norm = os.path.normpath(locked_cwd)
            ok = norm == str(target_resolved) or os.path.realpath(norm) == str(target_resolved)
        else:
            cp = Path(locked_cwd)
            cr = cp.resolve() if cp.exists() else Path(os.path.realpath(locked_cwd))
            ok = cr == target_resolved or bool(target_git_root is not None and inspect_git_context(cr).git_root == target_git_root)
        if ok:
            matched.append(tid)
    return matched


def _list_daemon_loaded_thread_ids(rpc: AppServerRpcClient, deadline: float) -> list[str]:
    loaded_ids, seen, cursor = [], set(), None
    for _ in range(100):
        res = rpc.request("thread/loaded/list", {"cursor": cursor, "limit": 100}, deadline=deadline)
        for entry in (res.get("data") if isinstance(res.get("data"), list) else ()):
            tid = entry.get("id") if isinstance(entry, dict) else entry
            if isinstance(tid, str) and tid and tid not in seen:
                seen.add(tid)
                loaded_ids.append(tid)
        next_cursor = res.get("nextCursor")
        if not isinstance(next_cursor, str) or not next_cursor or next_cursor == cursor:
            break
        cursor = next_cursor
    return loaded_ids


def _list_daemon_loaded_threads(
    rpc: AppServerRpcClient, deadline: float, inspect_local_git: bool = True
) -> tuple[set[str], list[LoadedTuiThread]]:
    loaded_ids = _list_daemon_loaded_thread_ids(rpc, deadline)
    threads: list[LoadedTuiThread] = []
    for read_res in rpc.request_batch([("thread/read", {"threadId": tid, "includeTurns": False}) for tid in loaded_ids], deadline=deadline):
        if isinstance(read_res, JsonRpcError):
            continue
        th = read_res.get("thread") if isinstance(read_res.get("thread"), dict) else read_res
        if not isinstance(th, dict) or th.get("ephemeral") or th.get("parentThreadId") is not None or (isinstance(th.get("source"), dict) and "subAgent" in th["source"]):
            continue
        if (parsed := _parse_loaded_tui_thread(th, inspect_local_git=inspect_local_git)) is not None:
            threads.append(parsed)
    threads.sort(key=lambda t: (t.updated_at, t.created_at, t.thread_id), reverse=True)
    return set(loaded_ids), threads


def _desktop_lock_resolution(locked: list[str], endpoint: str, scope: str) -> ThreadResolution:
    return ThreadResolution("desktop_writer_lock", locked_thread_ids=tuple(locked), endpoint=endpoint, detail=f"{scope} owned by Codex Desktop or VS Code (Layer B IPC, unsupported by CLI daemon attach).")


def _resolve_thread_with_client(
    rpc: AppServerRpcClient, endpoint: DaemonEndpoint, codex_home: Path,
    target_cwd: Path | None, session_id: str | None, select_latest: bool, deadline: float,
) -> ThreadResolution:
    local_git, ep_str = endpoint.transport == "unix", endpoint.display()
    is_local_host = local_git or _is_loopback_ws_host(endpoint.address)
    if session_id:
        session_id = _validate_session_id(session_id)
        loaded_id_set = set(_list_daemon_loaded_thread_ids(rpc, deadline))
        matched: LoadedTuiThread | None = None
        if session_id in loaded_id_set:
            with contextlib.suppress(JsonRpcError):
                res = rpc.request("thread/read", {"threadId": session_id, "includeTurns": False}, deadline=deadline)
                th = res.get("thread") if isinstance(res.get("thread"), dict) else res
                if isinstance(th, dict):
                    matched = _parse_loaded_tui_thread(th, inspect_local_git=local_git)
        if matched is not None:
            return ThreadResolution("matched", thread=matched, candidates=(matched,), endpoint=ep_str)
        locked = _find_conflicting_writer_locks(codex_home, target_cwd, session_id, loaded_id_set, rpc=rpc, deadline=deadline, inspect_local_git=local_git) if is_local_host else []
        return _desktop_lock_resolution(locked, ep_str, f"Session {session_id} is") if locked else ThreadResolution("not_found", endpoint=ep_str, detail=f"Session {session_id} is not loaded on the Codex Layer A daemon.")

    loaded_id_set, loaded_threads = _list_daemon_loaded_threads(rpc, deadline, inspect_local_git=local_git)
    assert target_cwd is not None
    target_resolved = target_cwd.resolve()
    git_ctx = inspect_git_context(target_resolved)
    target_git_root = git_ctx.git_root if (local_git and git_ctx.is_git_repo) else None
    matches = [t for t in loaded_threads if _thread_matches_target_cwd(t, target_resolved, target_git_root, allow_realpath_fallback=is_local_host)]
    if len(matches) == 1 or (len(matches) > 1 and select_latest):
        return ThreadResolution("matched", thread=matches[0], candidates=tuple(matches), endpoint=ep_str)
    if len(matches) > 1:
        return ThreadResolution("ambiguous", candidates=tuple(matches), endpoint=ep_str, detail=f"Found {len(matches)} loaded TUI sessions matching {target_resolved}. Pass --session <thread_id> or --latest.")
    locked = _find_conflicting_writer_locks(codex_home, target_resolved, None, loaded_id_set, rpc=rpc, deadline=deadline, inspect_local_git=local_git) if is_local_host else []
    return _desktop_lock_resolution(locked, ep_str, f"Active session(s) {', '.join(locked)} for {target_resolved} are") if locked else ThreadResolution("not_found", endpoint=ep_str, detail=f"No loaded terminal `codex` TUI session matched {target_resolved} on the Layer A daemon.")


def _extract_status_block_kind(status_obj: Any) -> Literal["approval_required", "user_input_required"] | None:
    if not isinstance(status_obj, dict) or status_obj.get("type") != "active" or not isinstance(status_obj.get("activeFlags"), list):
        return None
    flags = status_obj["activeFlags"]
    return "user_input_required" if "waitingOnUserInput" in flags else ("approval_required" if "waitingOnApproval" in flags else None)


def _classify_server_interactive_request(
    msg: dict[str, Any], thread_id: str
) -> tuple[Literal["approval_required", "user_input_required"], dict[str, Any], str] | None:
    method = msg.get("method")
    if "id" not in msg or not isinstance(method, str) or method not in (APPROVAL_REQUEST_METHODS | USER_INPUT_REQUEST_METHODS):
        return None
    params = _as_dict(msg.get("params"))
    if _extract_thread_id(params) not in {None, thread_id}:
        return None
    kind: Literal["approval_required", "user_input_required"] = "user_input_required" if method in USER_INPUT_REQUEST_METHODS else "approval_required"
    return kind, {"id": msg.get("id"), "method": method, "params": params}, _format_interactive_block_message(method, params)


def _drain_companion_approval_request(
    rpc: AppServerRpcClient, thread_id: str, fallback_kind: Literal["approval_required", "user_input_required"], deadline: float
) -> tuple[Literal["approval_required", "user_input_required"], dict[str, Any] | None, str]:
    grace_dl = min(deadline, time.monotonic() + APPROVAL_DETAIL_GRACE_SECONDS)
    while rpc.wait_readable(max(0.0, grace_dl - time.monotonic())):
        try:
            msg = rpc.next_message(grace_dl)
        except (TimeoutError, WebSocketClosedError):
            break
        if (classified := _classify_server_interactive_request(msg, thread_id)) is not None:
            return classified
    return fallback_kind, None, f"{fallback_kind}: Live TUI session is paused ({fallback_kind.replace('_', ' ')}) in terminal."


def _harvest_completed_turn_from_read(
    rpc: AppServerRpcClient, thread_id: str, target_turn_id: str | None, client_msg_id: str, preview_limit: int, deadline: float
) -> tuple[AttachOutcomeStatus | None, str | None, list[CommandRecord], list[str], list[str], str]:
    commands, changed_files, errors, final_message, outcome, harvested_tid = [], [], [], "", None, None
    with contextlib.suppress(Exception):
        read_res = rpc.request("thread/read", {"threadId": thread_id, "includeTurns": True}, deadline=min(deadline, time.monotonic() + 5.0))
        turns = raw_t if isinstance((raw_t := _as_dict(read_res.get("thread")).get("turns")), list) else []
        chosen = next((t for t in turns if isinstance(t, dict) and target_turn_id and t.get("id") == target_turn_id), None)
        if chosen is None and client_msg_id:
            chosen = next((t for t in reversed(turns) if isinstance(t, dict) and any(isinstance(it, dict) and it.get("type") in {"userMessage", "user_message"} and _user_msg_client_id(it) == client_msg_id for it in (t.get("items") or ()))), None)
        if chosen is None and turns and isinstance(turns[-1], dict):
            chosen = turns[-1]
        if chosen is not None and chosen.get("status") in {"completed", "failed", "interrupted"}:
            harvested_tid = chosen["id"] if isinstance(chosen.get("id"), str) and chosen["id"] else None
            for item in chosen.get("items") or ():
                if isinstance(item, dict):
                    final_message = _ingest_item(item, commands, changed_files, errors, preview_limit) or final_message
            outcome = _apply_turn_terminal_status(chosen, errors)
    return outcome, harvested_tid, commands, changed_files, errors, final_message


def _is_unmaterialized_rollout_error(exc: JsonRpcError) -> bool:
    lowered = exc.rpc_message.lower()
    return "no rollout found" in lowered or ("rollout" in lowered and "is empty" in lowered)


def _resolve_or_create_daemon_project_id(rpc: AppServerRpcClient, cwd: Path, deadline: float) -> str | None:
    def _pid(obj: Any) -> str | None:
        if isinstance(obj, dict):
            for cand in (_as_dict(obj.get("project")), obj):
                if isinstance((val := _first_present(cand, "id", "projectId")), str) and val.strip():
                    return val.strip()
        return None

    ctx = inspect_git_context(cwd)
    target_root = ctx.git_common_dir.parent.resolve() if (ctx.is_linked_worktree and ctx.git_common_dir is not None and ctx.git_common_dir.name == ".git") else (ctx.git_root.resolve() if ctx.git_root is not None else cwd.resolve())
    try:
        list_res = rpc.request("project/list", {}, deadline=deadline)
    except (JsonRpcError, DriverRuntimeError, TimeoutError, OSError):
        return None
    raw_projects = list_res.get("projects") if isinstance(list_res.get("projects"), list) else list_res.get("data")
    best_ancestor_id, best_depth = None, -1
    for proj in (raw_projects if isinstance(raw_projects, list) else ()):
        if not isinstance(proj, dict) or not (pid := _pid(proj)):
            continue
        raw_roots = [(_first_present(e, "path", "rootPath") if isinstance(e, dict) else e) for e in (proj.get("roots") if isinstance(proj.get("roots"), list) else ())]
        for rp in (*raw_roots, proj.get("rootPath"), proj.get("path")):
            if isinstance(rp, str) and rp.strip():
                with contextlib.suppress(OSError):
                    cand = Path(rp).resolve()
                    if cand == target_root:
                        return pid
                    if len(cand.parts) > 1 and target_root.is_relative_to(cand) and len(cand.parts) > best_depth:
                        best_depth, best_ancestor_id = len(cand.parts), pid
    if best_ancestor_id is not None:
        return best_ancestor_id
    digest = hashlib.sha256(str(target_root).encode("utf-8")).hexdigest()[:32]
    try:
        return _pid(rpc.request("project/create", {"idempotencyKey": f"codex-use-project:{digest}", "name": target_root.name or str(target_root), "rootPath": str(target_root)}, deadline=deadline))
    except (JsonRpcError, DriverRuntimeError, TimeoutError, OSError):
        return None


def _build_thread_start_params(
    cwd: Path, mode: WriteMode, model: str | None = None, effort: str | None = None,
    fast: bool = False, ultrafast: bool = False, service_tier: str | None = None,
    project_id: str | None = None, with_mcp: bool = False, approval_policy: str | None = "never",
) -> dict[str, Any]:
    params: dict[str, Any] = {"cwd": str(cwd), "sandbox": "read-only" if mode == "scout" else "workspace-write"}
    for key, val in (("projectId", project_id), ("approvalPolicy", approval_policy), ("model", _normalize_codex_model(model)), ("serviceTier", _resolve_requested_service_tier(fast, ultrafast, service_tier))):
        if val is not None:
            params[key] = val
    config: dict[str, Any] = {"shell_environment_policy.inherit": "core"}
    if effort is not None:
        config["model_reasoning_effort"] = _validate_codex_effort(effort)
    if not with_mcp:
        config["mcp_servers"] = {}
    params["config"] = config
    return params


def _synthesize_started_thread(start_res: dict[str, Any], fallback_cwd: Path, model: str | None = None) -> LoadedTuiThread:
    th_obj = start_res.get("thread") if isinstance(start_res.get("thread"), dict) else start_res
    resolved_model = start_res["model"] if isinstance(start_res.get("model"), str) and start_res["model"] else model
    if isinstance(th_obj, dict) and (parsed := _parse_loaded_tui_thread(th_obj, inspect_local_git=False)) is not None:
        return dataclasses.replace(parsed, model=resolved_model) if (parsed.model is None and resolved_model) else parsed
    tid = _first_present(_as_dict(th_obj), "id") or start_res.get("threadId")
    if not isinstance(tid, str) or not tid:
        raise DriverRuntimeError("thread/start did not return a valid thread id.")
    resolved_cwd, now_ts = fallback_cwd.resolve(), int(time.time())
    git_ctx = inspect_git_context(resolved_cwd)
    return LoadedTuiThread(tid, "", str(resolved_cwd), str(resolved_cwd), str(git_ctx.git_root) if git_ctx.is_git_repo and git_ctx.git_root else None, "idle", model=resolved_model, originator=NON_ORIGINATING_CLIENT_NAME, source="appServer", updated_at=now_ts, created_at=now_ts)


def _next_message_with_idle_guard(
    rpc: AppServerRpcClient, deadline: float, last_event_ts: float, idle_timeout: float | None
) -> tuple[dict[str, Any], float]:
    if rpc._pending or idle_timeout is None:
        return rpc.next_message(deadline), time.monotonic()
    while True:
        now = time.monotonic()
        if deadline - now <= 0:
            raise TimeoutError("Timed out waiting on Codex app-server WebSocket.")
        if (rem_idle := (last_event_ts + idle_timeout) - now) <= 0:
            raise _IdleTimeoutError()
        if not rpc.wait_readable(min(deadline - now, rem_idle)):
            if (time.monotonic() - last_event_ts) >= idle_timeout:
                raise _IdleTimeoutError()
            if time.monotonic() >= deadline:
                raise TimeoutError("Timed out waiting on Codex app-server WebSocket.")
            continue
        try:
            return rpc.next_message(min(deadline, last_event_ts + idle_timeout)), time.monotonic()
        except TimeoutError:
            if (time.monotonic() - last_event_ts) >= idle_timeout:
                raise _IdleTimeoutError() from None
            raise


def _dispatch_and_observe_turn(
    rpc: AppServerRpcClient, thread: LoadedTuiThread, req: AttachRequest, prompt: str,
    schema_dict: dict[str, Any] | None, preview_limit: int, deadline: float,
    client_msg_id: str | None = None, already_subscribed: bool = False,
    force_turn_start: bool = False, enforce_turn_scout_sandbox: bool = False,
) -> DaemonTurnObservation:
    thread_id, client_msg_id = thread.thread_id, client_msg_id or str(uuid.uuid4())
    input_items: list[dict[str, Any]] = [{"type": "text", "text": prompt, "text_elements": []}, *({"type": "localImage", "path": str(img), "detail": None} for img in req.images)]
    commands: list[CommandRecord] = []
    changed_files: list[str] = []
    errors: list[str] = []
    final_message, usage, event_count = "", None, 0
    target_turn_id = candidate_turn_id = None
    dispatch_method: Literal["thread/queue/add", "turn/start"] = "thread/queue/add"
    queued_behind_active_turn, subscribed = False, already_subscribed

    def _obs(status: AttachOutcomeStatus, *, turn_id: str | None = None, approval: dict[str, Any] | None = None, idle: bool = False, method_ov: Literal["thread/queue/add", "turn/start"] | None = None, queued_ov: bool | None = None) -> DaemonTurnObservation:
        return DaemonTurnObservation(thread_id, turn_id if turn_id is not None else target_turn_id, client_msg_id, method_ov or dispatch_method, queued_behind_active_turn if queued_ov is None else queued_ov, status, commands, changed_files, errors, final_message, usage, approval, event_count, idle)

    def _block_if_waiting(status_obj: Any, method_ov: Literal["thread/queue/add", "turn/start"] | None = None, queued_ov: bool | None = None) -> DaemonTurnObservation | None:
        if not req.wait_for_approval and (bk := _extract_status_block_kind(status_obj)) is not None:
            b_kind, req_info, b_msg = _drain_companion_approval_request(rpc, thread_id, bk, deadline)
            _append_unique(errors, b_msg)
            return _obs(b_kind, approval=req_info, method_ov=method_ov, queued_ov=queued_ov)
        return None

    def _check_block_or_close(msg: dict[str, Any], closed_note: str, method_ov: Literal["thread/queue/add", "turn/start"] | None = None, queued_ov: bool | None = None, check_status: bool = True) -> DaemonTurnObservation | None:
        if not req.wait_for_approval and (classified := _classify_server_interactive_request(msg, thread_id)) is not None:
            _append_unique(errors, classified[2])
            return _obs(classified[0], approval=classified[1], method_ov=method_ov, queued_ov=queued_ov)
        method, params = msg.get("method"), _as_dict(msg.get("params"))
        if not isinstance(method, str) or _extract_thread_id(params) not in {None, thread_id}:
            return None
        if method == "thread/closed":
            _append_unique(errors, closed_note)
            return _obs("thread_closed", method_ov=method_ov, queued_ov=queued_ov)
        return _block_if_waiting(params.get("status"), method_ov, queued_ov) if (check_status and method == "thread/status/changed") else None

    def _resume_status(timeout_cap: float) -> dict[str, Any] | None:
        res = rpc.request("thread/resume", {"threadId": thread_id, "excludeTurns": True}, deadline=min(deadline, time.monotonic() + timeout_cap))
        return st if isinstance((st := _as_dict(res.get("thread")).get("status")), dict) else None

    def _timeout_obs(exc: Exception, method_ov: Literal["thread/queue/add", "turn/start"] | None = None, queued_ov: bool | None = None) -> DaemonTurnObservation:
        is_idle = isinstance(exc, _IdleTimeoutError)
        _append_unique(errors, f"Idle timeout exceeded after {req.idle_timeout:g}s." if is_idle and req.idle_timeout is not None else f"timeout: Timed out after {req.timeout:g}s waiting for live TUI turn completion.")
        return _obs("timeout", idle=is_idle, method_ov=method_ov, queued_ov=queued_ov)

    try:
        current_status: dict[str, Any] = {"type": thread.status, "activeFlags": list(thread.active_flags)}
        if not subscribed:
            try:
                current_status = _resume_status(DEFAULT_DISCOVERY_TIMEOUT) or current_status
                subscribed = True
            except JsonRpcError as exc:
                if not _is_unmaterialized_rollout_error(exc):
                    raise DriverRuntimeError(str(exc)) from exc

        if subscribed:
            while rpc._pending:
                q_msg = rpc.next_message(deadline)
                event_count += 1
                if (early := _check_block_or_close(q_msg, "thread_closed: Live TUI session closed before turn start.", queued_ov=False, check_status=False)) is not None:
                    return early
                q_method, q_params = q_msg.get("method"), _as_dict(q_msg.get("params"))
                if _extract_thread_id(q_params) not in {None, thread_id}:
                    continue
                if q_method == "thread/status/changed" and isinstance(q_params.get("status"), dict):
                    current_status = q_params["status"]
                elif q_method == "turn/completed":
                    current_status = {"type": "idle", "activeFlags": []}
            if (blocked := _block_if_waiting(current_status, queued_ov=False)) is not None:
                return blocked

        is_active = current_status.get("type") == "active"
        resolved_tier = _resolve_requested_service_tier(req.fast, req.ultrafast, req.service_tier)
        normalized_model = _normalize_codex_model(req.model)
        has_turn_overrides = any((force_turn_start, enforce_turn_scout_sandbox, normalized_model is not None, req.effort is not None, resolved_tier is not None, schema_dict is not None))
        last_event_ts = time.monotonic()

        if is_active and (normalized_model is not None or req.effort is not None or resolved_tier is not None):
            while is_active:
                try:
                    msg, last_event_ts = _next_message_with_idle_guard(rpc, deadline, last_event_ts, req.idle_timeout)
                except (_IdleTimeoutError, TimeoutError) as exc:
                    return _timeout_obs(exc, method_ov="turn/start", queued_ov=True)
                event_count += 1
                if (early := _check_block_or_close(msg, "thread_closed: Live TUI session closed before turn start.", method_ov="turn/start", queued_ov=True)) is not None:
                    return early
                params = _as_dict(msg.get("params"))
                if _extract_thread_id(params) == thread_id and (msg.get("method") == "turn/completed" or (msg.get("method") == "thread/status/changed" and _as_dict(params.get("status")).get("type") == "idle")):
                    is_active = False

        if not is_active and has_turn_overrides:
            dispatch_method, queued_behind_active_turn = "turn/start", False
            turn_params: dict[str, Any] = {"threadId": thread_id, "clientUserMessageId": client_msg_id, "input": input_items}
            for k, v in (("model", normalized_model), ("effort", req.effort), ("serviceTier", resolved_tier), ("outputSchema", schema_dict), ("sandboxPolicy", {"type": "readOnly"} if enforce_turn_scout_sandbox else None)):
                if v is not None:
                    turn_params[k] = v
            start_res = rpc.request("turn/start", turn_params, deadline=deadline)
            last_event_ts = time.monotonic()
            if isinstance((tid_val := _as_dict(start_res.get("turn")).get("id")), str) and tid_val:
                target_turn_id = tid_val
        else:
            dispatch_method, queued_behind_active_turn = "thread/queue/add", is_active
            rpc.request("thread/queue/add", {"threadId": thread_id, "clientUserMessageId": client_msg_id, "input": input_items}, deadline=deadline)
            last_event_ts = time.monotonic()

        if not subscribed:
            post_status_type = "active"
            for _ in range(4):
                try:
                    st = _resume_status(5.0)
                    subscribed, post_status_type = True, str(st.get("type") or "active") if st else "active"
                    break
                except JsonRpcError as exc:
                    if not _is_unmaterialized_rollout_error(exc):
                        raise DriverRuntimeError(str(exc)) from exc
                    rpc.wait_readable(0.05)
            has_done = any(m.get("method") == "turn/completed" and _as_dict(m.get("params")).get("threadId") == thread_id for m in rpc._pending)
            if subscribed and post_status_type == "idle" and not has_done:
                h_outcome, h_tid, h_cmds, h_files, h_errs, h_msg = _harvest_completed_turn_from_read(rpc, thread_id, target_turn_id, client_msg_id, preview_limit, deadline)
                if h_outcome is not None:
                    commands[:], changed_files[:], errors[:], final_message = h_cmds, h_files, h_errs, h_msg
                    return _obs(h_outcome, turn_id=h_tid or target_turn_id)

        prior_turn_completed = not queued_behind_active_turn
        while True:
            try:
                msg, last_event_ts = _next_message_with_idle_guard(rpc, deadline, last_event_ts, req.idle_timeout)
            except (_IdleTimeoutError, TimeoutError) as exc:
                if (started_tid := target_turn_id or candidate_turn_id) is not None:
                    rpc.quiet_request("turn/interrupt", {"threadId": thread_id, "turnId": started_tid})
                return _timeout_obs(exc)
            except WebSocketClosedError as exc:
                _append_unique(errors, f"connection_closed: {exc}")
                return _obs("thread_closed")

            event_count += 1
            if (early := _check_block_or_close(msg, "thread_closed: Live TUI session closed before turn finished.")) is not None:
                return early
            method, params = msg.get("method"), _as_dict(msg.get("params"))
            if not isinstance(method, str) or _extract_thread_id(params) not in {None, thread_id}:
                continue

            if method == "turn/started":
                started_id = _as_dict(params.get("turn")).get("id")
                if isinstance(started_id, str) and started_id and target_turn_id is None and (not queued_behind_active_turn or prior_turn_completed):
                    candidate_turn_id = started_id
            elif method in {"item/started", "item/completed"}:
                item, item_turn_id = params.get("item"), params.get("turnId")
                if isinstance(item, dict) and item.get("type") in {"userMessage", "user_message"}:
                    item_cid = _user_msg_client_id(item)
                    if isinstance(item_turn_id, str) and item_turn_id and (item_cid == client_msg_id or (item_cid is None and target_turn_id is None and prior_turn_completed)):
                        target_turn_id, candidate_turn_id = item_turn_id, None
                    elif isinstance(item_cid, str) and item_cid != client_msg_id:
                        target_turn_id = None if target_turn_id == item_turn_id else target_turn_id
                        candidate_turn_id = None if candidate_turn_id == item_turn_id else candidate_turn_id
                        queued_behind_active_turn, prior_turn_completed = True, False
                    continue
                eff_tid = target_turn_id or candidate_turn_id
                if method == "item/completed" and isinstance(item, dict) and ((eff_tid is not None and item_turn_id == eff_tid) or (not queued_behind_active_turn and eff_tid is None)):
                    final_message = _ingest_item(item, commands, changed_files, errors, preview_limit) or final_message
            else:
                eff_tid = target_turn_id or candidate_turn_id
                is_ours = (eff_tid is not None and params.get("turnId") == eff_tid) or (not queued_behind_active_turn and eff_tid is None)
                if method == "thread/tokenUsage/updated" and is_ours:
                    usage = _extract_usage(params) or usage
                elif method == "error" and not params.get("willRetry", False) and is_ours:
                    if err := (_extract_error_text(params.get("error")) or _extract_error_text(params)):
                        _append_unique(errors, err)
                elif method == "turn/completed":
                    turn_obj = _as_dict(params.get("turn"))
                    completed_id = turn_obj.get("id") or params.get("turnId")
                    if queued_behind_active_turn and eff_tid is None:
                        prior_turn_completed = True
                        continue
                    if eff_tid is not None and completed_id != eff_tid:
                        continue
                    return _obs(_apply_turn_terminal_status(turn_obj, errors), turn_id=completed_id if isinstance(completed_id, str) else eff_tid)
    finally:
        rpc.quiet_request("thread/unsubscribe", {"threadId": thread_id})


def _finalize_audit_summary(
    *, worker: WorkerId, mode: RunMode, session_id: str | None, base_exit_code: int,
    raw_commands: list[CommandRecord], changed_files: list[str], errors: list[str],
    raw_final_message: str, usage: dict[str, Any] | None, log_path: Path, command: list[str],
    cwd: Path | None, base_sha: str | None, full_output: bool, status: str | None = None,
    schema_required: bool = False, schema_dict: dict[str, Any] | None = None,
    enforce_scout_clean: bool = False, pre_existing_dirty_files: list[str] | None = None,
    pre_dirty_digests: dict[str, tuple[int, str]] | None = None, pre_head_sha: str | None = None,
) -> AuditSummary:
    clear_git_context_cache()
    valid_cwd = cwd if (cwd is not None and cwd.exists()) else None
    git_diff_files, out_errors = collect_git_diff_files(valid_cwd, base=base_sha), list(errors)
    receipt, receipt_valid = parse_receipt(raw_final_message, schema=schema_dict)
    exit_code = base_exit_code

    if schema_required and status in {None, "completed"} and receipt_valid is not True:
        _append_unique(out_errors, "receipt_validation_failed: Final agent message did not satisfy the required receipt schema.")
        exit_code = EXIT_ERROR if exit_code == EXIT_OK else exit_code

    if enforce_scout_clean and mode == "scout":
        post_dirty = collect_dirty_files(valid_cwd)
        post_digests, baseline = _snapshot_dirty_digests(valid_cwd, post_dirty), set(pre_existing_dirty_files or ())
        new_or_modified = [p for p in post_dirty if p not in baseline or (pre_dirty_digests is not None and post_digests.get(p) != pre_dirty_digests.get(p))]
        head_mutated = pre_head_sha is not None and (inspect_git_context(valid_cwd).head_sha if valid_cwd else None) != pre_head_sha
        if changed_files or new_or_modified or head_mutated:
            _append_unique(out_errors, "scout_contract_violation: File changes were detected during a read-only scout run.")
            if exit_code != EXIT_IDLE_TIMEOUT:
                exit_code = EXIT_ERROR

    def _compact(rec: CommandRecord) -> CommandRecord:
        collapsed = " ".join(rec.command.split())
        if len(collapsed) > COMPACT_COMMAND_LIMIT:
            collapsed = collapsed[: COMPACT_COMMAND_LIMIT - 3] + "..."
        return CommandRecord(collapsed, rec.exit_code, rec.status, "" if rec.exit_code == 0 else rec.output_preview)

    return AuditSummary(
        worker, mode, session_id, exit_code, raw_commands if full_output else [_compact(r) for r in raw_commands],
        changed_files, git_diff_files, out_errors, None if (receipt_valid is True and not full_output) else raw_final_message,
        receipt, receipt_valid, usage, str(log_path), command, status, list(pre_existing_dirty_files or ()),
    )


def _execute_worker(
    adapter: WorkerAdapter, cmd: list[str], cwd: Path, mode: RunMode, prompt: str | None,
    log_path: Path, output_last_message: Path | None, base_sha: str | None = None,
    full_output: bool = False, timeout: float | None = None, idle_timeout: float | None = None,
    pre_existing_dirty_files: list[str] | None = None, pre_dirty_digests: dict[str, tuple[int, str]] | None = None,
    pre_head_sha: str | None = None, schema_required: bool = False, schema_dict: dict[str, Any] | None = None,
) -> AuditSummary:
    _unlink_stale_output_file(output_last_message)
    stdout_log_fd = _open_exclusive_private_file(log_path)
    stderr_log_fd = _open_exclusive_private_file(log_path.with_suffix(".stderr.log"))
    timeout_kind: Literal["idle", "wall"] | None = None

    try:
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE if prompt is not None else subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=stderr_log_fd, cwd=str(cwd), start_new_session=True, env=_child_env())
        except FileNotFoundError as exc:
            raise DriverRuntimeError(f"Worker binary not found when executing: {cmd[0]}") from exc

        stdin_writer: threading.Thread | None = None
        if prompt is not None and proc.stdin is not None:
            pipe, payload = proc.stdin, prompt.encode("utf-8")
            def _feed() -> None:
                with contextlib.suppress(BrokenPipeError, OSError):
                    pipe.write(payload)
                with contextlib.suppress(OSError):
                    pipe.close()
            stdin_writer = threading.Thread(target=_feed, daemon=True)
            stdin_writer.start()

        assert proc.stdout is not None
        stdout_fd, start_ts = proc.stdout.fileno(), time.monotonic()
        last_ts = start_ts

        def _check_expired(now: float) -> bool:
            nonlocal timeout_kind
            if idle_timeout is not None and (now - last_ts) >= idle_timeout:
                timeout_kind = "idle"
            elif timeout is not None and (now - start_ts) >= timeout:
                timeout_kind = "wall"
            else:
                return False
            if hasattr(os, "killpg"):
                with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                    os.killpg(proc.pid, signal.SIGKILL)
            for fn in (proc.kill, lambda: proc.wait(timeout=2.0)):
                with contextlib.suppress(ProcessLookupError, subprocess.TimeoutExpired, OSError):
                    fn()
            return True

        def _slice(now: float, cap: float) -> float:
            return min(cap, *(max(0.0, dl - now) for dl in ([last_ts + idle_timeout] if idle_timeout is not None else []) + ([start_ts + timeout] if timeout is not None else [])))

        sel = selectors.DefaultSelector()
        try:
            sel.register(stdout_fd, selectors.EVENT_READ)
            while not _check_expired(now := time.monotonic()):
                if not sel.select(_slice(now, 1.0)):
                    continue
                if not (chunk := os.read(stdout_fd, 65536)):
                    break
                last_ts = time.monotonic()
                os.write(stdout_log_fd, chunk)
        finally:
            for fn in (lambda: sel.unregister(stdout_fd), sel.close, proc.stdout.close):
                with contextlib.suppress(Exception):
                    fn()

        while timeout_kind is None and proc.poll() is None and not _check_expired(now := time.monotonic()):
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=_slice(now, 0.05))
                break
        if stdin_writer is not None:
            stdin_writer.join(timeout=1.0)

        os.lseek(stdout_log_fd, 0, os.SEEK_SET)
        with io.open(stdout_log_fd, "r", encoding="utf-8", errors="replace", closefd=False) as log_reader:
            parsed = adapter.parse_jsonl(log_reader, preview_limit=FULL_OUTPUT_PREVIEW_LIMIT if full_output else OUTPUT_PREVIEW_LIMIT)
        os.lseek(stderr_log_fd, 0, os.SEEK_SET)
        with io.open(stderr_log_fd, "r", encoding="utf-8", errors="replace", closefd=False) as err_reader:
            stderr_text = err_reader.read().strip()
    finally:
        for fd_to_close in (stdout_log_fd, stderr_log_fd):
            with contextlib.suppress(OSError):
                os.close(fd_to_close)

    errors = list(parsed.errors)
    if timeout_kind is not None:
        _append_unique(errors, f"Idle timeout exceeded after {idle_timeout:g}s." if timeout_kind == "idle" and idle_timeout is not None else f"Timed out after {timeout:g}s.")
        worker_exit, status_val = EXIT_IDLE_TIMEOUT, "timeout"
    else:
        worker_exit, status_val = (proc.returncode if proc.returncode is not None else EXIT_ERROR), None
        if worker_exit != 0 and not errors and stderr_text:
            _append_unique(errors, _preview(stderr_text, limit=600))

    raw_final = parsed.final_message
    if output_last_message is not None:
        if adapter.name == "codex":
            if worker_exit == 0 and (file_msg := _read_nofollow_regular_file(output_last_message)) and file_msg.strip():
                raw_final = file_msg.strip()
        elif raw_final:
            _write_nofollow_regular_file(output_last_message, raw_final)

    return _finalize_audit_summary(
        worker=adapter.name, mode=mode, session_id=parsed.session_id, base_exit_code=worker_exit,
        raw_commands=parsed.commands, changed_files=parsed.changed_files, errors=errors,
        raw_final_message=raw_final, usage=parsed.usage, log_path=log_path, command=cmd,
        cwd=cwd, base_sha=base_sha, full_output=full_output, status=status_val,
        schema_required=schema_required, schema_dict=schema_dict, enforce_scout_clean=(mode == "scout"),
        pre_existing_dirty_files=pre_existing_dirty_files, pre_dirty_digests=pre_dirty_digests, pre_head_sha=pre_head_sha,
    )


def _emit_json(payload: Any) -> None:
    print(json.dumps(dataclasses.asdict(payload) if dataclasses.is_dataclass(payload) and not isinstance(payload, type) else payload, indent=2, ensure_ascii=False))


def _resolve_image_paths(raw_images: list[str] | None) -> tuple[Path, ...]:
    resolved: list[Path] = []
    for raw in raw_images or ():
        if not (path := Path(raw)).is_file():
            raise ValidationError(f"Image file does not exist: {path}")
        resolved.append(path.resolve())
    return tuple(resolved)


def _load_optional_schema_dict(raw_schema: str | None) -> tuple[Path | None, dict[str, Any] | None]:
    if not raw_schema:
        return None, None
    if not (schema_path := Path(raw_schema)).is_file():
        raise ValidationError(f"Schema file does not exist: {schema_path}")
    try:
        loaded = json.loads(schema_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValidationError(f"Invalid JSON in schema file {schema_path}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise ValidationError(f"Schema file must contain a JSON object: {schema_path}")
    return schema_path.resolve(), loaded


def _record_and_observe_daemon_turn(
    rpc: AppServerRpcClient, endpoint: DaemonEndpoint, thread: LoadedTuiThread, req: AttachRequest,
    effective_cwd: Path | None, prompt: str, schema_dict: dict[str, Any] | None, log_path: Path,
    preview_limit: int, deadline: float, already_subscribed: bool = False,
    force_turn_start: bool = False, enforce_turn_scout_sandbox: bool = False,
) -> DaemonTurnObservation:
    with os.fdopen(_open_exclusive_private_file(log_path), "w", encoding="utf-8") as log_f:
        client_msg_id = str(uuid.uuid4())
        def _write(obj: dict[str, Any]) -> None:
            log_f.write(json.dumps(obj, ensure_ascii=False) + "\n")
            log_f.flush()
        _write({"type": "attach.session", "thread_id": thread.thread_id, "client_user_message_id": client_msg_id, "cwd": str(effective_cwd) if effective_cwd is not None else thread.cwd, "endpoint": endpoint.display()})
        rpc.set_log_sink(_write)
        try:
            obs = _dispatch_and_observe_turn(rpc, thread, req, prompt, schema_dict, preview_limit, deadline, client_msg_id=client_msg_id, already_subscribed=already_subscribed, force_turn_start=force_turn_start, enforce_turn_scout_sandbox=enforce_turn_scout_sandbox)
        finally:
            rpc.set_log_sink(None)
        _write({"type": "attach.turn", "thread_id": thread.thread_id, "turn_id": obs.turn_id, "client_user_message_id": obs.client_user_message_id, "queued_behind_active_turn": obs.queued_behind_active_turn, "status": obs.status, "errors": obs.errors})
    return obs


def _emit_resolution_failure(resolution: ThreadResolution, target_cwd: Path | None, session_id: str | None) -> int:
    cwd_str = str(target_cwd) if target_cwd else None
    spec: dict[str, tuple[str, int, dict[str, Any]]] = {
        "ambiguous": ("ambiguous_tui_threads", EXIT_INVALID_ARGS, {"cwd": cwd_str, "candidates": [c.to_candidate_dict() for c in resolution.candidates]}),
        "desktop_writer_lock": ("desktop_writer_lock", EXIT_LOCK_CONFLICT, {"cwd": cwd_str, "session_id": session_id, "locked_thread_ids": list(resolution.locked_thread_ids)}),
        "daemon_offline": ("daemon_offline", EXIT_ERROR, {}),
    }
    err, code, extra = spec.get(resolution.kind, ("session_not_found", EXIT_ERROR, {"cwd": cwd_str, "session_id": session_id}))
    _emit_json({"ok": False, "error": err, "message": resolution.detail, "endpoint": resolution.endpoint, **extra})
    return code


def _execute_daemon_flow(
    args: argparse.Namespace, req: AttachRequest, endpoint: DaemonEndpoint, codex_home: Path,
    prompt: str, schema_dict: dict[str, Any] | None, base_ref: str | None,
    *, always_create: bool, auto_daemon: bool, archive_after: bool = False,
) -> int:
    _unlink_stale_output_file(req.output_last_message)
    deadline, local_git = time.monotonic() + req.timeout, endpoint.transport == "unix"
    is_local_host = local_git or _is_loopback_ws_host(endpoint.address)
    preview_limit = FULL_OUTPUT_PREVIEW_LIMIT if args.full_output else OUTPUT_PREVIEW_LIMIT

    def _connect_or_fail() -> tuple[AppServerRpcClient, DaemonEndpoint] | int:
        if always_create:
            try:
                return _connect_daemon_rpc(endpoint, min(req.timeout, DEFAULT_DISCOVERY_TIMEOUT), auto_daemon, remote=req.remote, remote_auth_token_env=req.remote_auth_token_env, codex_home=codex_home)
            except DaemonOfflineError as exc:
                return _emit_resolution_failure(ThreadResolution("daemon_offline", endpoint=exc.endpoint, detail=str(exc)), req.cwd, req.session_id)
        try:
            return AppServerRpcClient(endpoint, connect_timeout=min(req.timeout, DEFAULT_DISCOVERY_TIMEOUT)), endpoint
        except DaemonOfflineError as exc:
            locked = _find_conflicting_writer_locks(codex_home, req.cwd, req.session_id, set(), inspect_local_git=local_git) if is_local_host else []
            if locked:
                return _emit_resolution_failure(_desktop_lock_resolution(locked, exc.endpoint, f"Active session(s) {', '.join(locked)} are"), req.cwd, req.session_id)
            if not auto_daemon:
                return _emit_resolution_failure(ThreadResolution("daemon_offline", endpoint=exc.endpoint, detail=str(exc)), req.cwd, req.session_id)
            try:
                return _connect_daemon_rpc(endpoint, min(req.timeout, DEFAULT_DISCOVERY_TIMEOUT), True, remote=req.remote, remote_auth_token_env=req.remote_auth_token_env, codex_home=codex_home)
            except DaemonOfflineError as retry_exc:
                return _emit_resolution_failure(ThreadResolution("daemon_offline", endpoint=retry_exc.endpoint, detail=str(retry_exc)), req.cwd, req.session_id)

    def _observe(rpc_client: AppServerRpcClient, ep: DaemonEndpoint, eff_cwd: Path | None, thread: LoadedTuiThread | None, create_new: bool) -> tuple[DaemonTurnObservation, str, Path, list[str], dict[str, tuple[int, str]], str | None]:
        if eff_cwd is not None:
            _maybe_exclude_local_prompt_dir(eff_cwd, args.prompt_file)
        log_path = _prepare_log_path(Path(args.log_dir) if args.log_dir else None, "codex", req.mode)
        valid_cwd = eff_cwd if (eff_cwd is not None and eff_cwd.exists()) else None
        pre_dirty = collect_dirty_files(valid_cwd)
        pre_digests = _snapshot_dirty_digests(valid_cwd, pre_dirty)
        pre_head = inspect_git_context(valid_cwd).head_sha if valid_cwd is not None else None
        if create_new:
            assert req.cwd is not None
            disc_dl = min(deadline, time.monotonic() + DEFAULT_DISCOVERY_TIMEOUT)
            proj_id = _resolve_or_create_daemon_project_id(rpc_client, req.cwd, disc_dl) if is_local_host else None
            start_params = _build_thread_start_params(req.cwd, req.mode, req.model, req.effort, req.fast, req.ultrafast, req.service_tier, proj_id, req.with_mcp, None if req.wait_for_approval else "never")
            thread = _synthesize_started_thread(rpc_client.request("thread/start", start_params, deadline=disc_dl), fallback_cwd=req.cwd, model=req.model)
        assert thread is not None
        try:
            obs = _record_and_observe_daemon_turn(rpc_client, ep, thread, req, eff_cwd, prompt, schema_dict, log_path, preview_limit, deadline, already_subscribed=create_new, force_turn_start=create_new, enforce_turn_scout_sandbox=(not create_new and req.mode == "scout"))
        finally:
            if archive_after:
                rpc_client.quiet_request("thread/archive", {"threadId": thread.thread_id})
        return obs, thread.thread_id, log_path, pre_dirty, pre_digests, pre_head

    outer_lock = acquire_ship_lock(req.cwd, "daemon-ship") if (always_create and req.mode == "ship" and req.cwd is not None) else contextlib.nullcontext()
    with outer_lock:
        conn = _connect_or_fail()
        if isinstance(conn, int):
            return conn
        rpc, endpoint = conn
        try:
            rpc.initialize(deadline=min(deadline, time.monotonic() + DEFAULT_DISCOVERY_TIMEOUT))
            if always_create:
                effective_cwd, matched, created = req.cwd, None, True
            else:
                resolution = _resolve_thread_with_client(rpc, endpoint, codex_home, req.cwd, req.session_id, req.select_latest, deadline=min(deadline, time.monotonic() + DEFAULT_DISCOVERY_TIMEOUT))
                created = resolution.kind == "not_found" and req.create and req.cwd is not None
                if not created and (resolution.kind != "matched" or resolution.thread is None):
                    return _emit_resolution_failure(resolution, req.cwd, req.session_id)
                matched = None if created else resolution.thread
                effective_cwd = req.cwd if req.cwd is not None else (Path(matched.resolved_cwd) if (matched and local_git) else None)
            inner_lock = acquire_ship_lock(effective_cwd, "attach-ship") if (not always_create and req.mode == "ship" and effective_cwd is not None and effective_cwd.exists()) else contextlib.nullcontext()
            with inner_lock:
                observation, final_tid, log_path, pre_dirty, pre_digests, pre_head = _observe(rpc, endpoint, effective_cwd, matched, created)
        finally:
            rpc.close()

    if req.output_last_message is not None and observation.final_message:
        _write_nofollow_regular_file(req.output_last_message, observation.final_message)
    base_exit = EXIT_IDLE_TIMEOUT if observation.idle_timed_out else (EXIT_OK if observation.status == "completed" else EXIT_ERROR)
    summary = _finalize_audit_summary(
        worker="codex", mode=req.mode, session_id=final_tid, base_exit_code=base_exit,
        raw_commands=observation.commands, changed_files=observation.changed_files, errors=observation.errors,
        raw_final_message=observation.final_message, usage=observation.usage, log_path=log_path,
        command=["codex-app-server", endpoint.display(), observation.dispatch_method, final_tid],
        cwd=effective_cwd, base_sha=base_ref, full_output=args.full_output, status=observation.status,
        schema_required=(req.schema_path is not None), schema_dict=schema_dict, enforce_scout_clean=(req.mode == "scout"),
        pre_existing_dirty_files=pre_dirty, pre_dirty_digests=pre_digests, pre_head_sha=pre_head,
    )
    _emit_json(_serialize_audit_summary(summary, full_output=args.full_output))
    return summary.exit_code


def _run_headless_slice(
    args: argparse.Namespace, adapter: WorkerAdapter, resolved_cwd: Path, cmd: list[str],
    out_msg: Path | None, schema_path: Path | None, schema_dict: dict[str, Any] | None,
    idle_timeout: float | None, lock_label: str,
) -> int:
    base_ref = _validate_git_ref_arg(args.base, "--base")
    raw_prompt = _read_prompt(args.prompt_file, args.prompt, required=True)
    assert raw_prompt is not None
    prompt = _apply_prompt_preamble(raw_prompt, raw_prompt=args.raw_prompt)
    _maybe_exclude_local_prompt_dir(resolved_cwd, args.prompt_file)
    log_path = _prepare_log_path(Path(args.log_dir) if args.log_dir else None, adapter.name, args.mode)
    with (acquire_ship_lock(resolved_cwd, lock_label) if args.mode == "ship" else contextlib.nullcontext()):
        pre_dirty = collect_dirty_files(resolved_cwd)
        summary = _execute_worker(
            adapter, cmd, resolved_cwd, args.mode, prompt, log_path, out_msg, base_sha=base_ref,
            full_output=args.full_output, timeout=args.timeout, idle_timeout=idle_timeout,
            pre_existing_dirty_files=pre_dirty, pre_dirty_digests=_snapshot_dirty_digests(resolved_cwd, pre_dirty),
            pre_head_sha=inspect_git_context(resolved_cwd).head_sha,
            schema_required=(schema_path is not None), schema_dict=schema_dict,
        )
    _emit_json(_serialize_audit_summary(summary, full_output=args.full_output))
    return EXIT_IDLE_TIMEOUT if summary.exit_code == EXIT_IDLE_TIMEOUT else (EXIT_OK if summary.exit_code == 0 else EXIT_ERROR)


def _handle_preflight(args: argparse.Namespace) -> int:
    result = get_adapter(args.worker).preflight(Path(args.cwd))
    _emit_json(result)
    return EXIT_OK if result.ok else EXIT_ERROR


def _handle_worktree_create(args: argparse.Namespace) -> int:
    if args.preflight and not args.worker:
        raise ValidationError("--preflight requires --worker <codex|dsh>.")
    repo_path, preflight_dict = Path(args.repo), None
    if args.preflight:
        ctx = inspect_git_context(repo_path)
        pf = get_adapter(args.worker).preflight(ctx.git_root if (ctx.is_git_repo and ctx.git_root) else repo_path)
        preflight_dict = dataclasses.asdict(pf)
        if not pf.ok:
            _emit_json({"ok": False, "error": "preflight_failed", "preflight": preflight_dict})
            return EXIT_ERROR
    result = create_worktree(repo_path, args.task, base=args.base, worktree_dir=Path(args.worktree_dir) if args.worktree_dir else None)
    if preflight_dict is not None:
        result["preflight"] = preflight_dict
    _emit_json(result)
    return EXIT_OK


def _handle_worktree_remove(args: argparse.Namespace) -> int:
    _emit_json(remove_worktree(Path(args.repo), Path(args.worktree), force=args.force, delete_branch=args.delete_branch, archive_tag=args.archive_tag))
    return EXIT_OK


def _handle_run(args: argparse.Namespace) -> int:
    with _scrubbed_env_scope(args.remote_auth_token_env):
        adapter = get_adapter(args.worker)
        if adapter.name == "codex":
            _reject_codex_dsh_only_flags(args.permission_mode, args.approval_policy, args.allow_danger)
        if args.daemon and adapter.name != "codex":
            raise ValidationError("--daemon is only supported for --worker codex.")
        if (args.keep_loaded or args.archive or args.no_auto_daemon) and not args.daemon:
            raise ValidationError("--keep-loaded, --archive, and --no-auto-daemon require --daemon.")
        if args.archive and args.keep_loaded:
            raise ValidationError("--archive and --keep-loaded are mutually exclusive.")
        if args.fast and args.ultrafast:
            raise ValidationError("--fast and --ultrafast are mutually exclusive.")
        _validate_positive_timeout(args.timeout, "--timeout")
        idle_timeout, base_ref = _validate_positive_timeout(args.idle_timeout, "--idle-timeout"), _validate_git_ref_arg(args.base, "--base")
        resolved_cwd, out_msg, images = _require_existing_dir(args.cwd), _prepare_output_last_message_path(args.output_last_message), _resolve_image_paths(args.image)
        schema_path, schema_dict = _load_optional_schema_dict(args.schema)

        if args.daemon:
            if args.add_dir:
                raise ValidationError("run --daemon does not support --add-dir.")
            raw_prompt = _read_prompt(args.prompt_file, args.prompt, required=True)
            assert raw_prompt is not None
            codex_home = _resolve_codex_home()
            endpoint = resolve_daemon_endpoint(args.remote, args.remote_auth_token_env, codex_home=codex_home)
            req = AttachRequest("codex", args.mode, resolved_cwd, effort=_validate_codex_effort(args.effort or "medium"), model=_normalize_codex_model(args.model), fast=args.fast, ultrafast=args.ultrafast, service_tier=_resolve_requested_service_tier(args.fast, args.ultrafast, args.service_tier), with_mcp=args.with_mcp, schema_path=schema_path, output_last_message=out_msg, images=images, timeout=args.timeout, idle_timeout=idle_timeout, remote=args.remote, remote_auth_token_env=args.remote_auth_token_env)
            return _execute_daemon_flow(args, req, endpoint, codex_home, _apply_prompt_preamble(raw_prompt, raw_prompt=args.raw_prompt), schema_dict, base_ref, always_create=True, auto_daemon=not args.no_auto_daemon, archive_after=args.archive)

        run_req = RunRequest(adapter.name, args.mode, resolved_cwd, args.effort, args.model, args.fast, args.ultrafast, args.service_tier, args.with_mcp, args.permission_mode, args.approval_policy, args.allow_danger, schema_path, out_msg, tuple(Path(p) for p in (args.add_dir or ())), images)
        return _run_headless_slice(args, adapter, resolved_cwd, adapter.build_run_cmd(run_req), out_msg, schema_path, schema_dict, idle_timeout, "ship")


def _handle_resume(args: argparse.Namespace) -> int:
    adapter = get_adapter(args.worker)
    if args.fast and args.ultrafast:
        raise ValidationError("--fast and --ultrafast are mutually exclusive.")
    _validate_positive_timeout(args.timeout, "--timeout")
    idle_timeout = _validate_positive_timeout(args.idle_timeout, "--idle-timeout")
    _validate_git_ref_arg(args.base, "--base")
    session_id, resolved_cwd = _validate_session_id(args.session), _require_existing_dir(args.cwd)
    schema_path, schema_dict = _load_optional_schema_dict(args.schema)
    out_msg = _prepare_output_last_message_path(args.output_last_message)
    req = ResumeRequest(worker=adapter.name, session_id=session_id, mode=args.mode, cwd=resolved_cwd, effort=args.effort, model=args.model, fast=args.fast, ultrafast=args.ultrafast, service_tier=args.service_tier, with_mcp=args.with_mcp, permission_mode=args.permission_mode, approval_policy=args.approval_policy, allow_danger=args.allow_danger, schema_path=schema_path, output_last_message=out_msg, add_dirs=tuple(Path(p) for p in (args.add_dir or ())), images=_resolve_image_paths(args.image))
    return _run_headless_slice(args, adapter, resolved_cwd, adapter.build_resume_cmd(req), out_msg, schema_path, schema_dict, idle_timeout, "ship-resume")


def _handle_review(args: argparse.Namespace) -> int:
    adapter = get_adapter(args.worker)
    _validate_positive_timeout(args.timeout, "--timeout")
    idle_timeout = _validate_positive_timeout(args.idle_timeout, "--idle-timeout")
    resolved_cwd = _require_existing_dir(args.cwd)
    base_ref, commit_ref = _validate_git_ref_arg(args.base, "--base"), _validate_git_ref_arg(args.commit, "--commit")
    prompt, out_msg = _read_prompt(args.prompt_file, args.prompt, required=False), _prepare_output_last_message_path(args.output_last_message)
    if (cmd := adapter.build_review_cmd(ReviewRequest(adapter.name, resolved_cwd, base_ref, args.uncommitted, commit_ref, args.model, prompt is not None, out_msg))) is None:
        _emit_json({"ok": False, "worker": adapter.name, "error": "unsupported_review", "message": "dsh --profile headless has no native review subcommand. Run host-side git diff review or pass --worker codex."})
        return EXIT_ERROR
    _maybe_exclude_local_prompt_dir(resolved_cwd, args.prompt_file)
    log_path = _prepare_log_path(Path(args.log_dir) if args.log_dir else None, adapter.name, "review")
    summary = _execute_worker(adapter, cmd, resolved_cwd, "review", prompt, log_path, out_msg, base_sha=base_ref, full_output=args.full_output, timeout=args.timeout, idle_timeout=idle_timeout)
    _emit_json(_serialize_audit_summary(summary, full_output=args.full_output))
    return EXIT_IDLE_TIMEOUT if summary.exit_code == EXIT_IDLE_TIMEOUT else (EXIT_OK if summary.exit_code == 0 else EXIT_ERROR)


def _handle_sessions(args: argparse.Namespace) -> int:
    with _scrubbed_env_scope(args.remote_auth_token_env):
        if args.worker != "codex":
            raise ValidationError("Live TUI session discovery is only supported for --worker codex.")
        _validate_positive_timeout(args.timeout, "--timeout")
        session_id = _validate_session_id(args.session) if getattr(args, "session", None) is not None else None
        target_cwd, codex_home = (_require_existing_dir(args.cwd) if args.cwd is not None else None), _resolve_codex_home()
        endpoint = resolve_daemon_endpoint(args.remote, args.remote_auth_token_env, codex_home=codex_home)
        local_git = endpoint.transport == "unix"
        is_local_host, deadline = local_git or _is_loopback_ws_host(endpoint.address), time.monotonic() + args.timeout
        ensure_daemon = bool(getattr(args, "ensure_daemon", False)) and not bool(getattr(args, "no_auto_daemon", False))
        try:
            rpc, endpoint = _connect_daemon_rpc(endpoint, min(args.timeout, 5.0), ensure_daemon, remote=args.remote, remote_auth_token_env=args.remote_auth_token_env, codex_home=codex_home)
        except DaemonOfflineError as exc:
            locked = _find_conflicting_writer_locks(codex_home, target_cwd, session_id, set(), inspect_local_git=local_git) if is_local_host else []
            _emit_json({"ok": False, "daemon_online": False, "error": "daemon_offline", "message": str(exc), "endpoint": exc.endpoint, "cwd": str(target_cwd) if target_cwd else None, "sessions": [], "desktop_locked_thread_ids": locked})
            return EXIT_ERROR
        try:
            rpc.initialize(deadline=deadline)
            loaded_id_set, threads = _list_daemon_loaded_threads(rpc, deadline=deadline, inspect_local_git=local_git)
            if target_cwd is not None:
                git_ctx = inspect_git_context(target_cwd)
                threads = [t for t in threads if _thread_matches_target_cwd(t, target_cwd, git_ctx.git_root if (local_git and git_ctx.is_git_repo) else None, allow_realpath_fallback=is_local_host)]
            if session_id is not None:
                threads = [t for t in threads if t.thread_id == session_id]
            locked = _find_conflicting_writer_locks(codex_home, target_cwd, session_id, loaded_id_set, rpc=rpc, deadline=deadline, inspect_local_git=local_git) if is_local_host else []
        finally:
            rpc.close()
        _emit_json({"ok": True, "daemon_online": True, "endpoint": endpoint.display(), "cwd": str(target_cwd) if target_cwd else None, "sessions": [t.to_candidate_dict() for t in threads], "desktop_locked_thread_ids": locked})
        return EXIT_OK


def _handle_attach(args: argparse.Namespace) -> int:
    with _scrubbed_env_scope(args.remote_auth_token_env):
        session_id = _validate_session_id(args.session) if args.session is not None else None
        if args.list:
            return _handle_sessions(args)
        if args.worker != "codex":
            raise ValidationError("Live TUI attach is only supported for --worker codex (Layer A app-server daemon).")
        _validate_positive_timeout(args.timeout, "--timeout")
        idle_timeout = _validate_positive_timeout(args.idle_timeout, "--idle-timeout")
        service_tier, base_ref = _resolve_requested_service_tier(args.fast, args.ultrafast, args.service_tier), _validate_git_ref_arg(args.base, "--base")
        if args.cwd is None and not session_id:
            raise ValidationError("Provide --cwd <dir> or --session <thread_id>.")
        if args.create and (args.cwd is None or session_id):
            raise ValidationError("--create requires --cwd <dir> and cannot be combined with --session <thread_id>.")
        target_cwd, codex_home = (_require_existing_dir(args.cwd) if args.cwd is not None else None), _resolve_codex_home()
        endpoint = resolve_daemon_endpoint(args.remote, args.remote_auth_token_env, codex_home=codex_home)
        if endpoint.transport != "unix" and target_cwd is None:
            raise ValidationError("--cwd is required when attaching over a non-unix daemon endpoint.")
        effort = _validate_codex_effort(args.effort) if args.effort is not None else None
        schema_path, schema_dict = _load_optional_schema_dict(args.schema)
        out_msg, raw_prompt = _prepare_output_last_message_path(args.output_last_message), _read_prompt(args.prompt_file, args.prompt, required=True)
        assert raw_prompt is not None
        req = AttachRequest("codex", args.mode, target_cwd, session_id, args.latest, args.create, effort, _normalize_codex_model(args.model), args.fast, args.ultrafast, service_tier, args.with_mcp, schema_path, out_msg, _resolve_image_paths(args.image), args.timeout, idle_timeout, args.wait_for_approval, args.remote, args.remote_auth_token_env)
        return _execute_daemon_flow(args, req, endpoint, codex_home, _apply_prompt_preamble(raw_prompt, raw_prompt=args.raw_prompt), schema_dict, base_ref, always_create=False, auto_daemon=(req.create or args.ensure_daemon) and not args.no_auto_daemon)


def _handle_audit(args: argparse.Namespace) -> int:
    adapter, base_ref, log_path = get_adapter(args.worker), _validate_git_ref_arg(args.base, "--base"), Path(args.log)
    if not log_path.is_file():
        raise ValidationError(f"Log file does not exist: {log_path}")
    with log_path.open("r", encoding="utf-8", errors="replace") as f:
        parsed = adapter.parse_jsonl(f, preview_limit=FULL_OUTPUT_PREVIEW_LIMIT if args.full_output else OUTPUT_PREVIEW_LIMIT)
    summary = _finalize_audit_summary(worker=adapter.name, mode=args.mode, session_id=parsed.session_id, base_exit_code=args.exit_code, raw_commands=parsed.commands, changed_files=parsed.changed_files, errors=parsed.errors, raw_final_message=parsed.final_message, usage=parsed.usage, log_path=log_path.resolve(), command=[], cwd=Path(args.cwd).resolve() if args.cwd else None, base_sha=base_ref, full_output=args.full_output)
    _emit_json(_serialize_audit_summary(summary, full_output=args.full_output))
    return EXIT_OK if summary.exit_code == 0 and not summary.errors else EXIT_ERROR


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="drive.py", description="Zero-dependency worker runner, worktree guard, and JSONL auditor for Codex-use.")
    sub = parser.add_subparsers(dest="subcommand", required=True)
    workers = sorted(ADAPTERS)

    def _add_sub(
        parent: Any, name: str, help_text: str, handler: Callable[[argparse.Namespace], int], *,
        req: tuple[str, ...] = (), opt: tuple[str, ...] = (), flags: tuple[str, ...] = (),
        worker_default: str | None = None, require_worker: bool = False, mode_choices: list[str] | None = None,
        mode_default: str | None = None, prompt: bool = False, raw_prompt: bool = True,
        codex: bool = False, io_args: bool = False, dsh: bool = False, remote: bool = False,
    ) -> argparse.ArgumentParser:
        p = parent.add_parser(name, help=help_text)
        if require_worker:
            p.add_argument("--worker", required=True, choices=workers)
        elif worker_default is not None:
            p.add_argument("--worker", default=worker_default, choices=workers)
        if mode_choices is not None:
            p.add_argument("--mode", required=(mode_default is None), default=mode_default, choices=mode_choices)
        for f in req:
            p.add_argument(f, required=True)
        for f in opt:
            p.add_argument(f)
        for f in flags:
            p.add_argument(f, action="store_true")
        if prompt:
            for f in ("--prompt-file", "--prompt"):
                p.add_argument(f)
            if raw_prompt:
                p.add_argument("--raw-prompt", action="store_true")
        if codex:
            for f in ("--effort", "--model", "--service-tier"):
                p.add_argument(f)
            for f in ("--fast", "--ultrafast", "--with-mcp"):
                p.add_argument(f, action="store_true")
        if io_args:
            p.add_argument("--timeout", type=float, default=DEFAULT_ATTACH_TIMEOUT)
            p.add_argument("--idle-timeout", type=float, default=None)
            for f in ("--schema", "--output-last-message", "--log-dir", "--base"):
                p.add_argument(f)
            p.add_argument("--image", action="append")
            p.add_argument("--full-output", action="store_true")
        if dsh:
            for f in ("--permission-mode", "--approval-policy"):
                p.add_argument(f)
            p.add_argument("--allow-danger", action="store_true")
            p.add_argument("--add-dir", action="append")
        if remote:
            for f in ("--remote", "--remote-auth-token-env"):
                p.add_argument(f)
        p.set_defaults(handler=handler)
        return p

    _add_sub(sub, "preflight", "Check worker binary, auth, and git workspace.", _handle_preflight, require_worker=True, req=("--cwd",))
    wt_sub = sub.add_parser("worktree", help="Create or remove isolated git worktrees.").add_subparsers(dest="wt_action", required=True)
    p_wtc = _add_sub(wt_sub, "create", "Create a linked worktree for a ship slice.", _handle_worktree_create, req=("--repo", "--task"), opt=("--worktree-dir",), flags=("--preflight",))
    p_wtc.add_argument("--base", default="HEAD")
    p_wtc.add_argument("--worker", choices=workers)
    p_wtr = _add_sub(wt_sub, "remove", "Remove a linked worktree safely.", _handle_worktree_remove, req=("--repo", "--worktree"), flags=("--force", "--delete-branch"))
    p_wtr.add_argument("--archive-tag", nargs="?", const="auto", default=None)

    _add_sub(sub, "run", "Launch a new headless worker session.", _handle_run, require_worker=True, mode_choices=["scout", "ship"], req=("--cwd",), flags=("--daemon", "--no-auto-daemon", "--keep-loaded", "--archive"), prompt=True, codex=True, io_args=True, dsh=True, remote=True)
    _add_sub(sub, "resume", "Resume an existing worker session in the same thread.", _handle_resume, require_worker=True, mode_choices=["scout", "ship"], mode_default="ship", req=("--session", "--cwd"), prompt=True, codex=True, io_args=True, dsh=True)
    p_rev = _add_sub(sub, "review", "Run non-interactive diff review.", _handle_review, require_worker=True, req=("--cwd",), opt=("--base", "--commit", "--model", "--output-last-message", "--log-dir"), flags=("--uncommitted", "--full-output"), prompt=True, raw_prompt=False)
    p_rev.add_argument("--timeout", type=float, default=DEFAULT_ATTACH_TIMEOUT)
    p_rev.add_argument("--idle-timeout", type=float, default=None)
    p_aud = _add_sub(sub, "audit", "Parse an existing worker JSONL log into an AuditSummary.", _handle_audit, require_worker=True, mode_choices=["scout", "ship", "review"], mode_default="ship", req=("--log",), opt=("--cwd", "--base"), flags=("--full-output",))
    p_aud.add_argument("--exit-code", type=int, default=0)
    p_ses = _add_sub(sub, "sessions", "List loaded terminal Codex TUI sessions on the Layer A app-server daemon.", _handle_sessions, worker_default="codex", opt=("--cwd",), flags=("--ensure-daemon",), remote=True)
    p_ses.add_argument("--timeout", type=float, default=DEFAULT_DISCOVERY_TIMEOUT)
    _add_sub(sub, "attach", "Attach to a live terminal Codex TUI session via the Layer A daemon without stealing locks.", _handle_attach, worker_default="codex", mode_choices=["scout", "ship"], mode_default="ship", opt=("--cwd", "--session"), flags=("--latest", "--list", "--create", "--ensure-daemon", "--no-auto-daemon", "--wait-for-approval"), prompt=True, codex=True, io_args=True, remote=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        return args.handler(args)
    except ValidationError as exc:
        _emit_json({"ok": False, "error": "invalid_arguments", "message": str(exc)})
        return EXIT_INVALID_ARGS
    except LockConflictError as exc:
        _emit_json({"ok": False, "error": "lock_conflict", "message": str(exc), "lock_file": str(exc.lock_file)})
        return EXIT_LOCK_CONFLICT
    except DriverRuntimeError as exc:
        _emit_json({"ok": False, "error": "runtime_error", "message": str(exc)})
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
