"""Run a raised organ in its own locked-down worker process (organ_worker.py).

Why: static checks on generated Python are never complete (str.format, getattr and friends), and
audit hooks are explicitly not a sandbox (PEP 578). So the gateway never imports organ code. Each
organ gets a worker process with:
- the base interpreter in isolated mode (`-I -S`): no site-packages, no PYTHON* variables, no cwd on path;
- an environment with nothing but what Windows needs to start Python: no API keys, no PATH;
- an empty temporary working folder;
- Windows: a job object with a memory cap, at most one process, no UI access, killed when the gateway
  goes away. Linux and macOS: an address-space cap, no file writes, no core dumps (set by the worker
  before any organ code loads);
- a wall-clock limit per call. A worker that hangs, crashes, floods or breaks the protocol is killed,
  that call fails, and the next call starts a fresh worker. The store lives in the parent, so no data
  is lost.

The worker cannot reach the database: it asks the parent for one of five store methods, with checked
arguments, at most `max_store_ops` times per call.

DockerOrganProcess runs the same worker inside a container instead, which also closes the gap a job
object leaves on Windows (it cannot stop file access): no network, read-only root, every capability
dropped, no privilege gain, an unprivileged user, caps on processes, memory and CPU, and only the
organ's code mounted, read-only. Choose it with KODOKU_SANDBOX=docker.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from .organ_runtime import Rejected, Store

WORKER = Path(__file__).with_name("organ_worker.py")
STORE_METHODS = {"put", "get", "all", "find", "delete"}


class OrganError(RuntimeError):
    """The tool raised an exception other than ValueError. The worker stays up."""


class OrganCrashed(OrganError):
    """The worker hung, died, sent garbage or broke a limit; it is killed. Messages never hold record values."""


def _interpreter() -> str:
    base = getattr(sys, "_base_executable", None)
    return base if base and Path(base).exists() else sys.executable


def _minimal_env() -> dict:
    env = {"PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
    for k in ("SYSTEMROOT", "WINDIR"):  # Windows needs these to start Python and load its crypto
        if k in os.environ:
            env[k] = os.environ[k]
    return env


class _Job:
    """Windows job object. Absent elsewhere, or if pywin32 is missing (then `active` is False)."""

    def __init__(self, memory_bytes: int):
        self.handle = None
        self.active = False
        if sys.platform != "win32":
            return
        try:
            import win32job
        except ImportError:
            return
        job = win32job.CreateJobObject(None, "")
        info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
        info["BasicLimitInformation"]["LimitFlags"] = (
            win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | win32job.JOB_OBJECT_LIMIT_JOB_MEMORY
            | win32job.JOB_OBJECT_LIMIT_ACTIVE_PROCESS | win32job.JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION)
        info["BasicLimitInformation"]["ActiveProcessLimit"] = 1
        info["JobMemoryLimit"] = memory_bytes
        win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
        ui = win32job.QueryInformationJobObject(job, win32job.JobObjectBasicUIRestrictions)
        ui["UIRestrictionsClass"] = (
            win32job.JOB_OBJECT_UILIMIT_DESKTOP | win32job.JOB_OBJECT_UILIMIT_DISPLAYSETTINGS
            | win32job.JOB_OBJECT_UILIMIT_EXITWINDOWS | win32job.JOB_OBJECT_UILIMIT_GLOBALATOMS
            | win32job.JOB_OBJECT_UILIMIT_HANDLES | win32job.JOB_OBJECT_UILIMIT_READCLIPBOARD
            | win32job.JOB_OBJECT_UILIMIT_SYSTEMPARAMETERS | win32job.JOB_OBJECT_UILIMIT_WRITECLIPBOARD)
        win32job.SetInformationJobObject(job, win32job.JobObjectBasicUIRestrictions, ui)
        self.handle = job

    def assign(self, pid: int) -> None:
        if self.handle is None:
            return
        import win32api
        import win32con
        import win32job
        h = win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, pid)
        try:
            win32job.AssignProcessToJobObject(self.handle, h)
        finally:
            win32api.CloseHandle(h)
        self.active = True

    def close(self) -> None:
        if self.handle is not None:
            import win32api
            win32api.CloseHandle(self.handle)  # KILL_ON_JOB_CLOSE ends anything still inside
            self.handle = None


class OrganProcess:
    def __init__(self, impl_path: str | Path, store: Store, call_timeout: float = 10.0,
                 memory_mb: int = 256, max_store_ops: int = 10_000, max_line_bytes: int = 4 << 20):
        self.impl_path = Path(impl_path).resolve()
        if not self.impl_path.is_file():
            raise FileNotFoundError(self.impl_path)
        self.store = store
        self.call_timeout = call_timeout
        self.memory = memory_mb << 20
        self.max_store_ops = max_store_ops
        self.max_line = max_line_bytes
        self.isolated = False  # True once a worker is running under an OS limit (job object or rlimits)
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._job: _Job | None = None
        self._lines: queue.Queue = queue.Queue()
        self._tmp: str | None = None
        self._view: Any = None

    # --- lifecycle ---------------------------------------------------------------------------

    def _start(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="kodoku-organ-")
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        self._proc = subprocess.Popen(
            [_interpreter(), "-I", "-S", str(WORKER), str(self.impl_path), str(self.memory)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=self._tmp,
            env=_minimal_env(), creationflags=flags, close_fds=True)
        self._job = _Job(self.memory)
        try:
            self._job.assign(self._proc.pid)
        except Exception:
            self._kill()
            raise
        self.isolated = self._job.active or sys.platform != "win32"
        self._lines = queue.Queue()
        threading.Thread(target=self._read, args=(self._proc, self._lines), daemon=True).start()
        self._send({"op": "load"})  # only now does organ code run, under the limits above
        msg = self._next(deadline=self.call_timeout)
        if msg.get("op") != "ready" or not msg.get("ok"):
            detail = str(msg.get("message", "no ready message"))[:500]
            self._kill()
            raise OrganCrashed(f"organ worker did not start: {detail}")

    def _read(self, proc: subprocess.Popen, lines: queue.Queue) -> None:
        try:
            while True:
                line = proc.stdout.readline(self.max_line + 1)
                if not line:
                    break
                lines.put(line)
                if len(line) > self.max_line or not line.endswith(b"\n"):
                    break
        except (OSError, ValueError):
            pass
        lines.put(None)

    def _kill(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                proc.kill()
                proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass
            for f in (proc.stdin, proc.stdout):
                try:
                    f.close()
                except OSError:
                    pass
        if self._job is not None:
            self._job.close()
            self._job = None
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)
            self._tmp = None

    def close(self) -> None:
        with self._lock:
            self._kill()

    def __del__(self) -> None:  # best effort; the job object also ends it when the gateway exits
        try:
            self._kill()
        except Exception:  # noqa: BLE001
            pass

    # --- protocol ----------------------------------------------------------------------------

    def _send(self, obj: dict) -> None:
        try:
            self._proc.stdin.write(json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n")
            self._proc.stdin.flush()
        except (OSError, ValueError, AttributeError):
            raise OrganCrashed("organ worker is gone")

    def _next(self, deadline: float) -> dict:
        try:
            line = self._lines.get(timeout=max(deadline, 0.001))
        except queue.Empty:
            raise OrganCrashed(f"organ timed out after {self.call_timeout:g}s")
        if line is None:
            code = self._proc.poll() if self._proc else None
            raise OrganCrashed(f"organ worker exited (code {code})")
        if len(line) > self.max_line or not line.endswith(b"\n"):
            raise OrganCrashed("organ worker sent a message over the size limit")
        try:
            msg = json.loads(line)
        except ValueError:
            raise OrganCrashed("organ worker broke the protocol")
        if not isinstance(msg, dict):
            raise OrganCrashed("organ worker broke the protocol")
        return msg

    def _store_op(self, method: Any, params: Any) -> Any:
        if method not in STORE_METHODS or not isinstance(params, list):
            raise TypeError("unknown store call")
        if not params or not isinstance(params[0], str) or not params[0]:
            raise TypeError("entity must be a non-empty string")
        entity, view = params[0], self._view or self.store
        if method == "put" and len(params) == 2 and isinstance(params[1], dict):
            return view.put(entity, params[1])
        if method in ("get", "delete") and len(params) == 2 and isinstance(params[1], (str, int)):
            return getattr(view, method)(entity, str(params[1]))
        if method == "all" and len(params) == 1:
            return view.all(entity)
        if method == "find" and len(params) == 2 and isinstance(params[1], dict) \
                and all(isinstance(k, str) for k in params[1]):
            return view.find(entity, **params[1])
        raise TypeError(f"bad arguments for store.{method}")

    def call(self, tool: str, args: dict, store: Any = None) -> dict:
        """Run one tool. Raises Rejected for a broken rule, OrganError if the tool raised, and
        OrganCrashed (after killing the worker) for a hang, crash, flood or protocol break."""
        import time
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                self._kill()
                self._start()
            try:
                self._view = store if store is not None else self.store  # the one call's view of the records
                return self._call(tool, args, time.monotonic() + self.call_timeout)
            except OrganCrashed:
                self._kill()  # the next call gets a fresh worker
                raise

    def _call(self, tool: str, args: dict, deadline: float) -> Any:
        import time
        self._send({"op": "call", "tool": tool, "args": args})
        ops = 0
        while True:
            msg = self._next(deadline - time.monotonic())
            op = msg.get("op")
            if op == "store":
                ops += 1
                if ops > self.max_store_ops:
                    raise OrganCrashed(f"organ made more than {self.max_store_ops} store calls in one tool call")
                try:
                    reply = {"op": "store_result", "ok": True, "value": self._store_op(msg.get("method"), msg.get("params"))}
                except (TypeError, ValueError) as e:
                    reply = {"op": "store_result", "ok": False, "message": str(e)[:300]}
                self._send(reply)
            elif op == "result":
                if msg.get("ok"):
                    return msg.get("value")
                if msg.get("kind") == "rejected":
                    raise Rejected(str(msg.get("message", ""))[:2000])
                raise OrganError(f"{tool} failed: {str(msg.get('message', 'error'))[:300]}")
            else:
                raise OrganCrashed("organ worker broke the protocol")


# --- Docker backend ------------------------------------------------------------------------------

# python:3.12-slim (3.12.16), pinned by digest on 2026-11-27. Same minor version as the interpreter Burn
# tests organs with, so an organ behaves the same in both.
DOCKER_IMAGE = "python:3.12-slim@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b"
# runc releases with the November 2025 container-escape fixes (CVE-2025-31133, -52565, -52881)
RUNC_FIXED = {(1, 2): 8, (1, 3): 3}
WORKER_ENV = ["PYTHONHASHSEED=0", "PYTHONDONTWRITEBYTECODE=1", "PYTHONIOENCODING=utf-8"]


def runc_problem(version: str) -> str:
    """Empty when this runc has the November 2025 escape fixes, else what is wrong."""
    import re
    m = re.match(r"(\d+)\.(\d+)\.(\d+)(?:-rc\.?(\d+))?", version or "")
    if not m:
        return f"runc version {version!r} is unknown, so the container-escape fixes cannot be confirmed"
    major, minor, patch = int(m[1]), int(m[2]), int(m[3])
    rc = int(m[4]) if m[4] else None
    if (major, minor) > (1, 4) or ((major, minor) == (1, 4) and (rc is None or rc >= 3)):
        return ""
    if (major, minor) in RUNC_FIXED and patch >= RUNC_FIXED[(major, minor)]:
        return ""
    return (f"runc {version} lacks the November 2025 container-escape fixes (CVE-2025-31133, CVE-2025-52565, "
            "CVE-2025-52881); update Docker to one with runc 1.2.8, 1.3.3, 1.4.0 or later")


def docker_runc_version(timeout: float = 30) -> str | None:
    try:
        out = subprocess.run(["docker", "version", "--format",
                              "{{range .Server.Components}}{{.Name}}={{.Version}} {{end}}"],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    for part in out.stdout.split():
        if part.startswith("runc="):
            return part[5:]
    return None


class DockerOrganProcess(OrganProcess):
    """Same protocol and limits as OrganProcess, with the worker inside a locked-down container."""

    def __init__(self, impl_path: str | Path, store: Store, call_timeout: float = 10.0, memory_mb: int = 256,
                 max_store_ops: int = 10_000, max_line_bytes: int = 4 << 20, start_timeout: float = 60.0,
                 image: str = DOCKER_IMAGE):
        super().__init__(impl_path, store, call_timeout, memory_mb, max_store_ops, max_line_bytes)
        self.start_timeout = start_timeout
        self.image = image
        self.memory_mb = memory_mb
        self._name: str | None = None
        version = docker_runc_version()
        self.runc = version
        self.warning = runc_problem(version) if version else "Docker is not reachable"

    def command(self, name: str, folder: str) -> list[str]:
        return ["docker", "run", "--rm", "-i", "--name", name, "--label", "kodoku=organ",
                "--network", "none", "--read-only", "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges",
                "--user", "65534:65534",  # nobody
                "--pids-limit", "16", "--memory", f"{self.memory_mb}m", "--memory-swap", f"{self.memory_mb}m",
                "--cpus", "1", "--ulimit", "core=0", "--ulimit", "nofile=64:64",
                "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=16m", "--workdir", "/tmp",
                "--log-driver", "none",
                "-v", f"{folder}:/organ:ro",
                "--entrypoint", "/usr/bin/env", self.image,
                # env -i: the image's own variables (PATH, GPG_KEY and so on) do not reach organ code either
                "-i", *WORKER_ENV, "/usr/local/bin/python", "-I", "-S", "/organ/organ_worker.py",
                "/organ/impl.py", str(self.memory)]

    def _start(self) -> None:
        import uuid
        if self.warning == "Docker is not reachable":
            raise OrganCrashed("organ sandbox: Docker is not reachable")
        self._tmp = tempfile.mkdtemp(prefix="kodoku-organ-")
        folder = Path(self._tmp) / "organ"
        folder.mkdir()
        shutil.copyfile(self.impl_path, folder / "impl.py")  # only these two files are visible inside
        shutil.copyfile(WORKER, folder / "organ_worker.py")
        self._name = f"kodoku-organ-{uuid.uuid4().hex[:16]}"
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        self._proc = subprocess.Popen(self.command(self._name, str(folder)), stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=flags,
                                      close_fds=True)
        self._job = None
        self.isolated = True
        self._lines = queue.Queue()
        threading.Thread(target=self._read, args=(self._proc, self._lines), daemon=True).start()
        self._send({"op": "load"})
        msg = self._next(deadline=self.start_timeout)  # pulling or starting a container takes longer than a call
        if msg.get("op") != "ready" or not msg.get("ok"):
            detail = str(msg.get("message", "no ready message"))[:500]
            self._kill()
            raise OrganCrashed(f"organ worker did not start: {detail}")

    def _kill(self) -> None:
        # Killing the docker client stops neither its container nor, on Windows, the com.docker.cli.exe
        # helper it starts, which holds the pipes open. So the container is removed by name first; that
        # ends the helper, the pipes close, and only then is the client cleaned up.
        name, self._name = self._name, None
        if name:
            try:
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60)
            except (OSError, subprocess.TimeoutExpired):
                pass
            if self._proc is not None:
                try:
                    self._proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    pass
        super()._kill()


def make_worker(impl_path: str | Path, store: Store, sandbox: str | None = None, **kw) -> OrganProcess:
    """`process` (the default) or `docker`, from the argument or KODOKU_SANDBOX."""
    sandbox = (sandbox or os.environ.get("KODOKU_SANDBOX") or "process").lower()
    if sandbox == "docker":
        return DockerOrganProcess(impl_path, store, **kw)
    if sandbox == "process":
        return OrganProcess(impl_path, store, **kw)
    raise ValueError(f"unknown sandbox {sandbox!r}; use process or docker")
