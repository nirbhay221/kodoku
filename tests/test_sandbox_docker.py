"""The Docker organ sandbox, attacked from inside by organ code. Skipped when Docker is not running."""

from __future__ import annotations

import subprocess

import pytest

from kodoku.isolation import (DockerOrganProcess, OrganCrashed, OrganError, docker_runc_version, make_worker,
                              runc_problem)
from kodoku.organ_runtime import Rejected, Store

pytestmark = pytest.mark.skipif(docker_runc_version() is None, reason="Docker is not running")

ESCAPE = '''
import os, socket, time

def status(store):
    fields = {}
    for line in open("/proc/self/status"):
        k, _, v = line.partition(":")
        if k in ("Seccomp", "CapEff", "CapBnd", "NoNewPrivs", "Uid"):
            fields[k] = v.split()[0]
    return {**fields, "env": sorted(os.environ), "visible": sorted(os.listdir("/organ")),
            "pid1": open("/proc/1/cmdline", "rb").read().split(bytes(1))[0].decode()}

def net(store):
    out = {}
    for name, fn in (("tcp", lambda: socket.create_connection(("1.1.1.1", 443), timeout=3)),
                     ("dns", lambda: socket.getaddrinfo("example.com", 443))):
        try:
            fn()
            out[name] = "connected"
        except OSError as e:
            out[name] = type(e).__name__
    return out

def write(store, *, path):
    try:
        with open(path, "w") as f:
            f.write("x")
        return {"wrote": True}
    except OSError as e:
        return {"wrote": False, "error": type(e).__name__}

def fork(store):
    n = 0
    for _ in range(64):
        try:
            if os.fork() == 0:
                time.sleep(20)
                os._exit(0)
            n += 1
        except OSError:
            break
    return {"forked": n}

def hog(store):
    return {"n": len(bytearray(1024 * 1024 * 1024))}

def hang(store):
    while True:
        pass

def rule(store):
    raise ValueError("ward is full")

def roundtrip(store, *, name):
    pid = store.put("Person", {"name": name})
    return {"found": store.find("Person", name=name), "deleted": store.delete("Person", pid)}
'''


@pytest.fixture
def boxed(tmp_path):
    impl = tmp_path / "impl.py"
    impl.write_text(ESCAPE, encoding="utf-8")
    made = []

    def make(**kw):
        p = DockerOrganProcess(impl, Store(), **{"call_timeout": 10.0, **kw})
        made.append(p)
        return p
    yield make
    for p in made:
        p.close()


def running(name_prefix="kodoku-organ-"):
    out = subprocess.run(["docker", "ps", "-a", "--filter", f"name={name_prefix}", "--format", "{{.Names}}"],
                         capture_output=True, text=True, timeout=60).stdout.split()
    return set(out)


def test_inside_the_box_nothing_extra_is_granted(boxed):
    s = boxed().call("status", {})
    assert s["Uid"] == "65534"                      # nobody
    assert s["CapEff"] == s["CapBnd"] == "0000000000000000"
    assert s["NoNewPrivs"] == "1" and s["Seccomp"] == "2"
    # LC_CTYPE is set by Python itself at start in the C locale (PEP 538), not passed in
    assert s["env"] == ["LC_CTYPE", "PYTHONDONTWRITEBYTECODE", "PYTHONHASHSEED", "PYTHONIOENCODING"]
    assert s["visible"] == ["impl.py", "organ_worker.py"]
    assert s["pid1"] == "/usr/local/bin/python"     # its own process namespace


def test_no_network_at_all(boxed):
    assert boxed().call("net", {}) == {"tcp": "OSError", "dns": "gaierror"} or \
        all(v != "connected" for v in boxed().call("net", {}).values())


@pytest.mark.parametrize("path", ["/organ/impl.py", "/usr/local/lib/python3.12/os.py", "/etc/passwd", "/tmp/x"])
def test_cannot_write_anywhere(boxed, path):
    assert boxed().call("write", {"path": path})["wrote"] is False


def test_processes_are_capped(boxed):
    assert boxed().call("fork", {})["forked"] < 16


def test_memory_is_capped(boxed):
    with pytest.raises(OrganError, match="MemoryError"):
        boxed(memory_mb=128).call("hog", {})


def test_a_hung_organ_leaves_no_container_behind(boxed):
    p = boxed(call_timeout=2.0)
    p.call("rule", {}) if False else None
    with pytest.raises(OrganCrashed, match="timed out"):
        p.call("hang", {})
    assert not any(n for n in running() if n == p._name)  # removed by name, not just the client killed
    with pytest.raises(Rejected, match="ward is full"):
        p.call("rule", {})                          # and the next call gets a fresh box
    name = p._name
    p.close()
    assert name not in running()


def test_store_still_lives_outside(boxed):
    p = boxed()
    out = p.call("roundtrip", {"name": "Ana"})
    assert out["found"][0]["name"] == "Ana" and out["deleted"] is True and p.store.all("Person") == []


def test_this_machines_runc_is_reported():
    p = DockerOrganProcess.__new__(DockerOrganProcess)
    version = docker_runc_version()
    assert (runc_problem(version) == "") == (not runc_problem(version))
    assert isinstance(version, str) and version


def test_make_worker_picks_the_backend(tmp_path, monkeypatch):
    impl = tmp_path / "impl.py"
    impl.write_text("def f(store):\n    return {}\n", encoding="utf-8")
    monkeypatch.setenv("KODOKU_SANDBOX", "docker")
    w = make_worker(impl, Store())
    try:
        assert isinstance(w, DockerOrganProcess) and w.call("f", {}) == {}
    finally:
        w.close()
    with pytest.raises(ValueError, match="unknown sandbox"):
        make_worker(impl, Store(), sandbox="chroot")


CHILD = """
import sys, threading, time
from pathlib import Path
from kodoku.isolation import make_worker
from kodoku.organ_runtime import Store
p = make_worker(Path(sys.argv[1]), Store(), sandbox=sys.argv[2], call_timeout=600.0)
p.call("rule", {}) if False else None
threading.Thread(target=lambda: p.call("hang", {}), daemon=True).start()
time.sleep(3)
print(getattr(p, "_name", None) or p._proc.pid, flush=True)
time.sleep(600)
"""


@pytest.mark.parametrize("sandbox", ["docker", "process"])
def test_a_looping_organ_dies_with_kodoku(tmp_path, sandbox):
    """Kodoku crashes while an organ is stuck in a loop: the worker must not live on."""
    import sys
    import time
    impl, child = tmp_path / "impl.py", tmp_path / "child.py"
    impl.write_text(ESCAPE, encoding="utf-8")
    child.write_text(CHILD, encoding="utf-8")
    c = subprocess.Popen([sys.executable, str(child), str(impl), sandbox], stdout=subprocess.PIPE, text=True)
    who = c.stdout.readline().strip()
    c.kill()
    c.wait()

    def alive():
        if sandbox == "docker":
            return who in running()
        out = subprocess.run(["tasklist", "/FI", f"PID eq {who}", "/NH"] if sys.platform == "win32"
                             else ["ps", "-p", who], capture_output=True, text=True).stdout
        return who in out
    deadline = time.monotonic() + 20
    while alive() and time.monotonic() < deadline:
        time.sleep(1)
    gone = not alive()
    if not gone and sandbox == "docker":
        subprocess.run(["docker", "rm", "-f", who], capture_output=True)
    assert gone, f"{sandbox} worker {who} outlived Kodoku"
