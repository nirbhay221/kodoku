"""Run a command with a time limit that really ends.

`subprocess.run(timeout=...)` kills only the direct child. On Windows a grandchild that holds the output
pipe (git-remote-https, for example) then keeps the caller waiting for as long as it lives.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys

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


def run_limited(cmd: list[str], timeout: float, **options) -> subprocess.CompletedProcess:
    """Like `subprocess.run` with captured output and no stdin, but a timeout ends the whole tree."""
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         start_new_session=not WINDOWS, **options)
    try:
        out, err = p.communicate(timeout=timeout)
    except BaseException:
        kill_tree(p)
        try:
            p.communicate(timeout=5)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        raise
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)
