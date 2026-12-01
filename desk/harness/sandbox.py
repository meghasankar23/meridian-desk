from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

WORKSPACE_DIR = Path("workspace").resolve()

SANDBOX_TOOL_SPEC: dict[str, Any] = {
    "toolSpec": {
        "name": "run_python",
        "description": (
            "Execute Python code inside an isolated sandbox with NO network access "
            "and ONLY /workspace mounted (cannot read host home directory or reach internet)."
        ),
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "Python code to execute in /workspace"},
                    "timeout_sec": {"type": "integer", "description": "Max execution seconds (default 15)"},
                },
                "required": ["code"],
            }
        },
    }
}

# Injected bootstrap that jails filesystem access to workspace and disables sockets
_JAIL_WRAPPER = """
import builtins, os, socket, sys

ALLOWED_ROOT = os.path.abspath(os.environ["SANDBOX_ROOT"])
os.chdir(ALLOWED_ROOT)

def _check_path(p):
    if isinstance(p, int):
        return
    target = os.path.abspath(os.path.join(ALLOWED_ROOT, os.fsdecode(p)))
    if target != ALLOWED_ROOT and not target.startswith(ALLOWED_ROOT + os.sep):
        raise PermissionError(f"Sandbox access denied outside workspace: {p}")

_orig_open = builtins.open
def _safe_open(file, *args, **kwargs):
    _check_path(file)
    return _orig_open(file, *args, **kwargs)
builtins.open = _safe_open

for _fn_name in ("listdir", "scandir", "stat", "lstat", "remove", "unlink", "mkdir", "makedirs", "rmdir", "rename", "replace"):
    if hasattr(os, _fn_name):
        _orig_fn = getattr(os, _fn_name)
        def _make_wrapped(fn):
            def _wrapped(path=".", *a, **kw):
                _check_path(path)
                return fn(path, *a, **kw)
            return _wrapped
        setattr(os, _fn_name, _make_wrapped(_orig_fn))

_orig_exists = os.path.exists
def _safe_exists(path):
    try:
        _check_path(path)
        return _orig_exists(path)
    except PermissionError:
        return False
os.path.exists = _safe_exists

class _BlockedSocket:
    def __init__(self, *a, **kw):
        raise PermissionError("Sandbox network access is disabled (--network none)")
socket.socket = _BlockedSocket
socket.create_connection = lambda *a, **kw: (_ for _ in ()).throw(PermissionError("Sandbox network access is disabled"))

exec(compile(os.environ["SANDBOX_CODE"], "<sandbox>", "exec"), {"__name__": "__main__"})
"""


def _docker_ready() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        r = subprocess.run(["docker", "info"], capture_output=True, text=True, timeout=3)
        return r.returncode == 0
    except Exception:
        return False


def execute_in_sandbox(code: str, timeout_sec: int = 15, workspace: Path = WORKSPACE_DIR) -> tuple[str, dict[str, Any]]:
    workspace.mkdir(parents=True, exist_ok=True)
    timeout_sec = max(1, min(int(timeout_sec), 30))

    if _docker_ready():
        cmd = [
            "docker", "run", "--rm", "--network", "none", "--read-only",
            "--tmpfs", "/tmp:rw,noexec,nosuid,size=32m",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--memory", "128m", "--cpus", "0.5",
            "-v", f"{workspace}:/workspace:rw", "-w", "/workspace",
            "python:3.11-slim", "python3", "-c", code,
        ]
        backend = "docker"
        env = None
    else:
        # Isolated subprocess jail (no host env vars, network sockets blocked, filesystem jailed to workspace)
        cmd = [sys.executable, "-I", "-B", "-c", _JAIL_WRAPPER]
        backend = "isolated-jail"
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(workspace),
            "SANDBOX_ROOT": str(workspace),
            "SANDBOX_CODE": code,
        }

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_sec + 5, cwd=str(workspace), env=env)
    except subprocess.TimeoutExpired:
        return "error", {"error": f"Sandbox execution timed out after {timeout_sec}s."}
    except OSError as e:
        return "error", {"error": f"Sandbox launch failed: {e}"}

    status = "success" if proc.returncode == 0 else "error"
    return status, {
        "backend": backend,
        "returncode": proc.returncode,
        "stdout": proc.stdout[:4000],
        "stderr": proc.stderr[:2000],
    }
