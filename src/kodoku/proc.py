"""Run a command with a time limit that really ends.

`subprocess.run(timeout=...)` kills only the direct child. On Windows a grandchild that holds the output
pipe (git-remote-https, for example) then keeps the caller waiting for as long as it lives.
"""

from __future__ import annotations

import os
import queue
import signal
import subprocess
import sys
import threading
import time

WINDOWS = sys.platform == "win32"


def kill_tree(p: subprocess.Popen) -> None:
    if WINDOWS:
        # the parent must still be alive here, or taskkill cannot find its children
        taskkill = os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "taskkill.exe")
        try:
            subprocess.run([taskkill, "/T", "/F", "/PID", str(p.pid)], capture_output=True, timeout=15,
                           stdin=subprocess.DEVNULL, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
    p.kill()


def run_limited(cmd: list[str], timeout: float, input: bytes | str | None = None,
                **options) -> subprocess.CompletedProcess:
    """Like `subprocess.run` with captured output, but a timeout ends the whole tree.
    stdin is empty unless `input` is given."""
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL if input is None else subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         start_new_session=not WINDOWS, **options)
    try:
        out, err = p.communicate(input=input, timeout=timeout)
    except BaseException:
        kill_tree(p)
        try:
            p.communicate(timeout=5)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        raise
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def run_until(cmd: list[str], timeout: float, feed, input: bytes | None = None, stop=None,
              **options) -> tuple[int, bool, bytes]:
    """Give each stdout line to `feed`; when it returns True, or `stop()` does (asked twice a second),
    end the whole tree at once.
    Returns (exit code, ended early, stderr)."""
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL if input is None else subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         start_new_session=not WINDOWS, **options)
    lines: queue.Queue = queue.Queue()
    err: list[bytes] = []

    def write() -> None:
        try:
            p.stdin.write(input)
            p.stdin.close()
        except (OSError, ValueError):
            pass  # the command ended before it read everything

    def read() -> None:
        try:
            for line in p.stdout:
                lines.put(line)
        except (OSError, ValueError):
            pass
        lines.put(None)

    def errors() -> None:
        try:
            err.append(p.stderr.read())
        except (OSError, ValueError):
            pass

    threads = [threading.Thread(target=t, daemon=True) for t in (read, errors) + ((write,) if input is not None else ())]
    for t in threads:
        t.start()
    end, early = time.monotonic() + timeout, False
    try:
        while True:
            try:
                line = lines.get(timeout=min(0.5, max(0.01, end - time.monotonic())))
            except queue.Empty:
                line = b""
            if line is None:
                break
            if (line and feed(line)) or (stop is not None and stop()):
                early = True
                break
            if time.monotonic() > end:
                raise subprocess.TimeoutExpired(cmd, timeout)
        if early:
            kill_tree(p)
        try:
            p.wait(timeout=15 if early else max(1.0, end - time.monotonic()))
        except subprocess.TimeoutExpired:
            if not early:
                raise
    except BaseException:
        kill_tree(p)
        raise
    threads[1].join(timeout=5)
    return (0 if early else p.returncode), early, b"".join(err)
