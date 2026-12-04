"""The web page's server: what the page is told, the person's confirmation, sign-in, and requests from elsewhere."""
from __future__ import annotations

import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

from kodoku import bridges as B
from kodoku import links as L
from kodoku.web import App, export_app, handler_for
from test_bridges import BRIDGE, _approve, _without_planned_links
from test_links import run  # noqa: F401 - the two-part fixture


@pytest.fixture
def served(run):  # noqa: F811
    """A real server on a free port; yields a request function and the App."""
    apps = []

    def start(password=None):
        app = App(run, set(), password)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(app, secure=False))
        host = f"127.0.0.1:{srv.server_address[1]}"
        app.hosts = {host}
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        apps.append((app, srv))

        def req(method, path, body=None, headers=None, cookie=""):
            c = http.client.HTTPConnection(host, timeout=30)
            h = {"Host": host, **({"X-Kodoku": "1", "Origin": f"http://{host}", "Content-Type": "application/json"}
                                  if method == "POST" else {}), **({"Cookie": cookie} if cookie else {}), **(headers or {})}
            c.request(method, path, json.dumps(body).encode() if body is not None else None, h)
            r = c.getresponse()
            data = r.read()
            c.close()
            try:
                data = json.loads(data)
            except ValueError:
                pass
            return r.status, dict(r.getheaders()), data
        return req, app

    yield start
    for app, srv in apps:
        srv.shutdown()
        srv.server_close()
        app.gw.close()


def test_the_page_is_served_with_a_strict_policy_and_unknown_hosts_are_refused(served):
    req, _ = served()
    status, headers, body = req("GET", "/")
    assert status == 200 and "default-src 'none'" in headers["Content-Security-Policy"]
    assert headers["X-Content-Type-Options"] == "nosniff" and b"<html" in body.lower()
    assert req("GET", "/api/state", headers={"Host": "evil.example"})[0] == 400  # DNS rebinding
    assert req("GET", "/etc/passwd")[0] == 404


def test_a_post_from_another_page_is_refused(served):
    req, _ = served()
    status, _, body = req("POST", "/api/call", {"name": "hospital__admit", "arguments": {"name": "X"}},
                          headers={"Origin": "http://evil.example"})
    assert status == 403 and "did not come from the app's own page" in body["error"]
    assert req("POST", "/api/call", {"name": "hospital__admit", "arguments": {}}, headers={"X-Kodoku": "0"})[0] == 403


def test_a_change_runs_only_with_the_exact_text_the_person_was_shown(served):
    req, app = served()
    args = {"name": "finder__take_person", "arguments": {"record": {"name": "Amina"}}}
    app.gw.organs["finder"].call("report_missing", name="Amina")
    _, _, first = req("POST", "/api/call", args)
    assert "Go ahead?" in first["confirm"]
    _, _, wrong = req("POST", "/api/call", {**args, "confirmed": first["confirm"] + " "})
    assert "confirm" in wrong and app.gw.organs["finder"].call("missing")["still_missing"] == ["Amina"]
    _, _, done = req("POST", "/api/call", {**args, "confirmed": first["confirm"]})
    assert "confirm" not in done and app.gw.organs["finder"].call("missing")["still_missing"] == []


def test_with_a_password_nothing_is_answered_before_sign_in(served):
    req, _ = served(password="correct horse battery")
    assert req("GET", "/api/state")[0] == 401
    assert req("POST", "/api/login", {"password": "wrong"})[0] == 403
    status, headers, _ = req("POST", "/api/login", {"password": "correct horse battery"})
    cookie = headers["Set-Cookie"].split(";")[0]
    assert status == 200 and "HttpOnly" in headers["Set-Cookie"] and "SameSite=Strict" in headers["Set-Cookie"]
    assert req("GET", "/api/state", cookie=cookie)[0] == 200


def test_state_tells_the_page_every_project_the_refused_links_and_the_bridges(run):  # noqa: F811
    _without_planned_links(run)
    _approve(run, [BRIDGE])
    L.check_links(run, samples=10)
    app = App(run, set(), None)
    try:
        st = app.state()
        assert {p["organ"]: p["fate"] for p in st["app"]["projects"]} == {"finder": "keep", "hospital": "keep"}
        (ln,) = st["links"]
        assert ln["id"] == BRIDGE["id"] and ln["bridge"] is True and st["links_refused_detail"] == []
    finally:
        app.gw.close()


def test_a_refused_link_comes_with_its_ends(run):  # noqa: F811
    L.check_links(run, samples=5)
    (run / "raise" / "hospital" / "impl.py").write_text("tampered", encoding="utf-8")
    app = App(run, set(), None)
    try:
        (r,) = app.state()["links_refused_detail"]
        assert (r["from"], r["to"], r["carries"]) == ("hospital", "finder", "Person") and r["reason"]
    finally:
        app.gw.close()


def test_export_keeps_the_approved_bridges(run, tmp_path):  # noqa: F811
    _without_planned_links(run)
    _approve(run, [BRIDGE])
    L.check_links(run, samples=10)
    files = export_app(run, tmp_path / "out")
    assert "judge/relink.json" in files
    assert [ln["id"] for ln in L.plan_links(tmp_path / "out")] == [BRIDGE["id"]]
    assert B.relink_path(tmp_path / "out").is_file()


def test_a_port_already_in_use_is_refused_not_shared():
    from kodoku.web import Server, handler_for
    first = Server(("127.0.0.1", 0), handler_for(None, secure=False))
    try:
        with pytest.raises(OSError):
            Server(("127.0.0.1", first.server_address[1]), handler_for(None, secure=False))
    finally:
        first.server_close()
