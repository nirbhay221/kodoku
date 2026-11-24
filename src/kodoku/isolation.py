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
        entity = params[0]
        if method == "put" and len(params) == 2 and isinstance(params[1], dict):
            return self.store.put(entity, params[1])
        if method in ("get", "delete") and len(params) == 2 and isinstance(params[1], (str, int)):
            return getattr(self.store, method)(entity, str(params[1]))
        if method == "all" and len(params) == 1:
            return self.store.all(entity)
        if method == "find" and len(params) == 2 and isinstance(params[1], dict) \
                and all(isinstance(k, str) for k in params[1]):
            return self.store.find(entity, **params[1])
        raise TypeError(f"bad arguments for store.{method}")

    def call(self, tool: str, args: dict) -> dict:
        """Run one tool. Raises Rejected for a broken rule, OrganError if the tool raised, and
        OrganCrashed (after killing the worker) for a hang, crash, flood or protocol break."""
        import time
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                self._kill()
                self._start()
            try:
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
