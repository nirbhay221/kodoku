"""The front door: apps served side by side, the build form's gates, and a build's order of stages and stops.
The stage commands are replaced by a recorder here; the stages themselves are tested in their own files."""
from __future__ import annotations

import json
import threading
import time
from http.server import ThreadingHTTPServer

import pytest

from kodoku import build as K
from kodoku.hub import Hub, hub_handler, load_sample
from test_links import run  # noqa: F401 - the two-part fixture
from test_web import served  # noqa: F401


def _wait(builds, bid, state, seconds=30):  # a busy machine (a Docker build beside the suite) once took over 10
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        st = builds.get(bid)
        if st["state"] == state:
            return st
        time.sleep(0.02)
    raise AssertionError(f"build stayed {builds.get(bid)['state']}: {builds.get(bid)}")


class Recorder:
    """Stands in for the kodoku command: records each call and plays what a real stage leaves on disk."""

    def __init__(self, fail_at=None, relink_code=0):
        self.calls, self.fail_at, self.relink_code = [], fail_at, relink_code

    def __call__(self, args, env):
        self.calls.append((args, env))
        if args[0] == self.fail_at:
            return 2, ["it broke"]
        if args[0] == "drain":
            (K.Path(args[3]) / "20260101T000000Z").mkdir(parents=True)
            (K.Path(args[3]) / "20260101T000000Z" / "run.json").write_text("{}", encoding="utf-8")
        if args[0] == "relink" and "--approve" not in args:
            return self.relink_code, []
        return 0, [f"{args[0]} ran", '· command finished']


@pytest.fixture
def builds(tmp_path):
    def make(runner, cap=50.0):
        return K.Builds(tmp_path / "builds", tmp_path / "apps", ["--provider", "anthropic"], cap,
                        workdir=tmp_path, runner=runner)
    return make


LINKS = ["https://github.com/a/old-one", "https://github.com/b/old-two.git"]


def test_a_build_runs_each_stage_and_stops_twice_for_a_person(builds):
    rec = Recorder()
    b = builds(rec)
    st = b.start("Disaster Relief", LINKS)
    st = _wait(b, st["id"], "waiting")
    assert st["waiting"] == "approve-plan" and [c[0][0] for c in rec.calls] == ["drain", "judge"]
    assert "--assess" in rec.calls[0][0] and rec.calls[0][1]["KODOKU_MAX_USD"] == "50.00"
    with pytest.raises(K.BuildError, match="one at a time"):
        b.start("other", LINKS)
    with pytest.raises(K.BuildError, match="say who you are"):
        b.approve(st["id"], " ")
    b.approve(st["id"], "Ana Lima")
    st = _wait(b, st["id"], "waiting")
    assert st["waiting"] == "approve-bridges"
    assert [c[0][0] for c in rec.calls] == ["drain", "judge", "answer", "raise", "links", "relink"]
    assert rec.calls[2][0][-3:] == ["--by", "Ana Lima", "--approve"]
    b.approve(st["id"], "Ana Lima")
    st = _wait(b, st["id"], "done")
    assert [c[0][0] for c in rec.calls][-2:] == ["relink", "export"] and st["app"].startswith("disaster-relief-")
    jar = K.yaml.safe_load((b.root / st["id"] / "jar.yaml").read_text("utf-8"))
    assert jar == {"field": "disaster-relief", "organs": [{"id": "old-one", "repo": LINKS[0]},
                                                         {"id": "old-two", "repo": LINKS[1]}]}


def test_no_bridge_to_approve_goes_straight_to_export(builds):
    rec = Recorder(relink_code=1)
    b = builds(rec)
    st = _wait(b, b.start("x", LINKS)["id"], "waiting")
    b.approve(st["id"], "Ana")
    st = _wait(b, st["id"], "done")
    assert [c[0][0] for c in rec.calls][-2:] == ["relink", "export"]


def test_a_stage_that_fails_stops_the_build_and_says_why(builds):
    b = builds(Recorder(fail_at="judge"))
    st = _wait(b, b.start("x", LINKS)["id"], "failed")
    assert st["problem"].startswith("judge stopped") and "it broke" in st["problem"]
    assert not b.busy()  # a failed build does not block the next one


def test_a_build_the_server_was_running_when_it_stopped_is_marked_failed(builds, tmp_path):
    gate = threading.Event()

    def slow(args, env):
        gate.wait(5)
        return 0, []
    b = builds(slow)
    bid = b.start("x", LINKS)["id"]
    again = builds(Recorder())
    st = again.get(bid)
    gate.set()
    assert st["state"] == "failed" and "restarted" in st["problem"]


def test_the_form_is_checked_before_anything_runs():
    with pytest.raises(K.BuildError, match="2 to 8 links"):
        K.make_jar("relief", LINKS[:1])
    with pytest.raises(K.BuildError, match="must use https"):
        K.make_jar("relief", ["http://github.com/a/b", LINKS[0]])
    with pytest.raises(K.BuildError, match="listed twice"):
        K.make_jar("relief", [LINKS[0], LINKS[0] + ".git"])
    with pytest.raises(K.BuildError, match="name the field"):
        K.make_jar("!!", LINKS)
    with pytest.raises(K.BuildError, match="no such build"):
        K.Builds.get(K.Builds.__new__(K.Builds), "../../etc")


@pytest.fixture
def hub_server(run, tmp_path):  # noqa: F811
    servers = []

    def start(builds=None, code=None, public_demo=False):
        hub = Hub(run, set(), None, public_demo, builds, code)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), hub_handler(hub, secure=False))
        host = f"127.0.0.1:{srv.server_address[1]}"
        hub.hosts.add(host)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append((hub, srv))
        import http.client

        def req(method, path, body=None, headers=None):
            c = http.client.HTTPConnection(host, timeout=30)
            h = {"Host": host, **({"X-Kodoku": "1", "Origin": f"http://{host}"} if method == "POST" else {}),
                 **(headers or {})}
            c.request(method, path, json.dumps(body).encode() if body is not None else None, h)
            r = c.getresponse()
            data = r.read()
            c.close()
            try:
                data = json.loads(data)
            except ValueError:
                pass
            return r.status, dict(r.getheaders()), data
        return req, hub
    yield start
    for hub, srv in servers:
        srv.shutdown()
        srv.server_close()
        hub.close()


def test_the_hub_serves_each_app_under_its_name_and_may_frame_it(hub_server):
    req, _ = hub_server()
    status, headers, body = req("GET", "/")
    assert status == 200 and b"<title>Kodoku</title>" in body and "frame-src 'self'" in headers["Content-Security-Policy"]
    _, _, hub = req("GET", "/api/hub")
    (a,) = hub["apps"]
    assert a["name"] == "test" and a["parts"] == ["finder", "hospital"] and hub["builds"] is False
    status, headers, _ = req("GET", "/apps/test/")
    assert status == 200 and "frame-ancestors 'self'" in headers["Content-Security-Policy"]
    assert req("GET", "/apps/test")[1]["Location"] == "/apps/test/"
    assert req("GET", "/apps/test/api/state")[2]["served"] == ["finder", "hospital"]
    assert req("GET", "/apps/nope/api/state")[0] == 404
    assert req("GET", "/api/state")[0] == 404  # no app answers at the top
    assert req("GET", "/", headers={"Host": "evil.example"})[0] == 400


def test_builds_are_refused_when_off_or_without_the_code(hub_server, builds):
    req, _ = hub_server()
    status, _, body = req("POST", "/api/build", {"field": "x", "links": LINKS, "code": "anything"})
    assert status == 403 and "building is off" in body["error"]
    req, _ = hub_server(builds(Recorder()), code="open sesame")
    status, _, body = req("POST", "/api/build", {"field": "x", "links": LINKS, "code": "wrong"})
    assert status == 403 and "wrong access code" in body["error"]
    status, _, body = req("POST", "/api/build", {"field": "x", "links": LINKS, "code": "open sesame"},
                          headers={"Origin": "http://evil.example"})
    assert status == 403
    status, _, body = req("POST", "/api/build", {"field": "x", "links": LINKS, "code": "open sesame"})
    assert status == 200 and body["state"] == "running"
    assert req("GET", "/api/builds/" + body["id"])[2]["field"] == "x"
    assert req("GET", "/api/builds/..%2f..")[0] == 404


def test_sample_records_load_once_through_the_real_tools(run):  # noqa: F811
    (run / "sample.json").write_text(json.dumps({"calls": [
        {"part": "hospital", "tool": "admit", "arguments": {"name": "Sample Person", "ward": "B2"}},
        {"part": "hospital", "tool": "admit", "arguments": {"name": ""}},  # the tool's own rules refuse it
        {"part": "morgue", "tool": "x", "arguments": {}}]}), encoding="utf-8")
    hub = Hub(run, set(), None, public_demo=True)
    try:
        a = hub.app("test")
        assert [r["name"] for r in a.gw.organs["hospital"].call("list_admissions")["records"]] == ["Sample Person"]
        problems = json.loads((run / "live" / "sample-loaded").read_text("utf-8"))["problems"]
        assert len(problems) == 2 and problems[1] == "morgue is not served"
        assert load_sample(a) == []  # once per store
        audit = (run / "live" / "audit.jsonl").read_text("utf-8")
        assert "sample data loaded by the server" in audit
    finally:
        hub.close()


def test_a_sample_record_can_point_at_one_made_before_it(run):  # noqa: F811
    """Tools make their own ids, so a sample comment can only name its review through the earlier result."""
    (run / "sample.json").write_text(json.dumps({"calls": [
        {"part": "hospital", "tool": "admit", "as": "first", "arguments": {"name": "Sample Person"}},
        {"part": "hospital", "tool": "admit", "arguments": {"name": "${first.id}"}},
        {"part": "hospital", "tool": "admit", "arguments": {"name": "${nobody.id}"}}]}), encoding="utf-8")
    hub = Hub(run, set(), None, public_demo=True)
    try:
        recs = hub.app("test").gw.organs["hospital"].call("list_admissions")["records"]
        names = sorted(r["name"] for r in recs)  # the store keeps no order
        assert len(names) == 2 and "Sample Person" in names and "${first.id}" not in names and "" not in names
        problems = json.loads((run / "live" / "sample-loaded").read_text("utf-8"))["problems"]
        assert problems == ["hospital.admit: ${nobody.id} names no earlier result"]
    finally:
        hub.close()
