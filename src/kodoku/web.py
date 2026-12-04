"""The fused app as a web page, for a person with a browser and nothing else.

The page is one more client of the gateway: every read and every change goes through the same MCP server that
`kodoku gateway` serves, so it can do exactly what the gateway allows. A change is asked about twice on purpose:
the first request returns the gateway's own confirmation text and changes nothing (it is audited as declined);
only a second request that carries that exact text back is answered yes. If the records moved in between, the
text differs and the person is asked again.

Only the Python standard library is used. On this computer (127.0.0.1) there is no sign-in. Served anywhere else
it needs KODOKU_WEB_PASSWORD, and the host name it is reached by must be named.
- The Host header must be a name this app is served under, so another site cannot reach it by DNS rebinding.
- Every request that does something needs a custom header and a matching Origin, so another site cannot send it.
- Text from records is only ever set as text, and the page's policy forbids inline and foreign scripts.
- Asking a question in words calls a model and costs money, so it is off unless `--ask` is given. An answer can
  never change records: every confirmation it meets is declined.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import threading
import time
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import urlsplit

from . import obs
from .fuse import Gateway, link_view, open_app, serve_gateway

MAX_BODY = 256 * 1024
SESSION_HOURS = 12
LOOPBACK = ("127.0.0.1", "localhost")


class Server(ThreadingHTTPServer):
    """A port held by another program is refused, not shared. On Windows SO_REUSEADDR lets a second server bind
    the same port, and requests then go to whichever one Windows picks."""
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            import socket
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()
FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
         "/app.css": ("app.css", "text/css; charset=utf-8")}
POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; "
          "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


class App:
    def __init__(self, run_dir: str | Path, hosts: set[str], password: str | None, model=None,
                 gateway: Gateway | None = None):
        self.run_dir = Path(run_dir)
        self.gw = gateway or open_app(self.run_dir, who="web")
        self.server = serve_gateway(self.gw)
        self.hosts, self.password, self.model = hosts, password, model
        self.gw.extractor = self.gw.extractor or model  # the bridges' AI parts use the same model as questions
        self.lock, self.ask_lock = threading.Lock(), threading.Lock()
        self.sessions: dict[str, float] = {}
        self.wrong: list[float] = []

    # --- sign-in -------------------------------------------------------------------------

    def login(self, password: str) -> str | None:
        with self.lock:
            now = time.monotonic()
            self.wrong = [t for t in self.wrong if now - t < 60]
            if len(self.wrong) >= 20:
                return None
            if not hmac.compare_digest(password.encode("utf-8"), (self.password or "").encode("utf-8")):
                self.wrong.append(now)
                return None
            self.sessions = {k: t for k, t in self.sessions.items() if now - t < SESSION_HOURS * 3600}
            token = secrets.token_urlsafe(32)
            self.sessions[token] = now
            return token

    def signed_in(self, token: str) -> bool:
        if self.password is None:
            return True
        with self.lock:
            at = self.sessions.get(token)
        return at is not None and time.monotonic() - at < SESSION_HOURS * 3600

    # --- what the page can ask for ---------------------------------------------------------

    def state(self) -> dict:
        tools = [{**{k: t[k] for k in ("name", "target", "description", "read_only", "rules", "input_schema")}}
                 for t in self.gw.catalogue()]
        return {"app": self._about(), "served": sorted(self.gw.organs), "refused": self.gw.refused, "tools": tools,
                "links": [link_view(ln) for _, ln in sorted(self.gw.links.items())],
                "links_refused": self.gw.links_refused, "links_refused_detail": self._refused_links(),
                "audit": self.gw.audit_problem or "ok",
                "can_ask": self.model is not None}

    def _refused_links(self) -> list[dict]:
        """Each planned link that is not served, with its ends, for drawing."""
        from .links import plan_links
        try:
            planned = {ln["id"]: ln for ln in plan_links(self.run_dir)}
        except Exception:  # noqa: BLE001 - a plan that cannot be read leaves the ids and reasons only
            planned = {}
        return [{"id": lid, "reason": why, **{k: planned.get(lid, {}).get(k, "") for k in ("from", "to", "carries", "plain")}}
                for lid, why in sorted(self.gw.links_refused.items())]

    def _about(self) -> dict:
        """Which dead projects each part came from, as the approved plan says."""
        try:
            plan = json.loads((self.run_dir / "judge" / "plan.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"field": "", "projects": [], "parts": []}
        from .judge import targets_of
        caps = plan["capabilities"]
        return {"field": plan["jar"], "projects": [  # every dead project in the jar, and what the Judge decided
            {k: o.get(k) for k in ("organ", "fate", "into", "reason")} for o in plan["organs"]], "parts": [
            {"target": t, "organs": organs,
             "does": [c["plain"] for c in caps if any(s["organ"] in organs for s in c["sources"])][:8]}
            for t, organs in sorted(targets_of(plan["organs"]).items())]}

    def call(self, meta_tool: str, args: dict, confirmed: str | None) -> dict:
        import anyio
        import mcp_types as t
        from mcp import Client

        asked: list[str] = []

        async def elicit(ctx, params):
            asked.append(params.message)
            if confirmed is not None and hmac.compare_digest(params.message.encode("utf-8", "replace"),
                                                             confirmed.encode("utf-8", "replace")):
                return t.ElicitResult(action="accept", content={"ok": True})
            return t.ElicitResult(action="decline")

        async def go():
            async with Client(self.server, elicitation_callback=elicit) as c:
                return await c.call_tool(meta_tool, args)

        with self.lock:  # one call at a time: an organ worker answers one call at a time
            r = anyio.run(go)
        body = "\n".join(getattr(x, "text", "") for x in (r.content or []))
        if asked and asked[-1] != confirmed:
            return {"confirm": asked[-1]}  # nothing was changed; the person has not seen this text yet
        if r.is_error:
            return {"error": body or "the tool failed"}
        try:
            return {"result": json.loads(body)}
        except ValueError:
            return {"result": body}

    def ask(self, question: str) -> dict:
        from .agent import Budget
        from .live import ask, save_answer
        if self.model is None:
            return {"error": "asking in words is switched off here; use the tools"}
        if not self.ask_lock.acquire(blocking=False):
            return {"error": "another question is being answered; try again in a moment"}
        try:
            gw = open_app(self.run_dir, who="web-ask")
            try:
                res = ask(gw, self.model, question, lambda message: False, budget=Budget(max_turns=30, max_seconds=1800))
            finally:
                gw.close()
            save_answer(self.run_dir, question, res)
        finally:
            self.ask_lock.release()
        if res.answer is None:
            return {"error": f"no answer: {res.outcome}: {res.detail[:300]}"}
        return {"answer": res.answer, "used": res.used_tools}

    def proposals(self) -> dict:
        from .automate import open_queue
        q = open_queue(self.run_dir)
        try:
            return {"waiting": _plain(q.all("pending"))}
        finally:
            q.close()

    def decide(self, pid: str, sha: str, yes: bool, by: str, note: str) -> dict:
        """`sha` is the hash of the proposal the person was shown; another one is not decided on."""
        from .automate import approve, open_queue, reject
        q = open_queue(self.run_dir)
        try:
            p = q.get(pid)
            if p is None or p["sha"] != sha:
                return {"error": "this proposal is not the one you were shown; load the list again"}
            with self.lock:
                r = approve(self.gw, q, pid, by) if yes else reject(q, pid, by, note)
            return {"status": r["status"], "detail": r["detail"]}
        finally:
            q.close()


def _plain(x):
    """Hidden and direction-changing characters written out, so a person sees exactly what they decide on."""
    if isinstance(x, str):
        return obs.plain(x)
    if isinstance(x, list):
        return [_plain(v) for v in x]
    return {obs.plain(str(k)): _plain(v) for k, v in x.items()} if isinstance(x, dict) else x


def _text(d: dict, key: str, most: int) -> str:
    v = d.get(key, "")
    if not isinstance(v, str) or len(v) > most:
        raise ValueError(f"{key} must be text of at most {most} characters")
    return v


def handler_for(app: App | None, secure: bool, hosts: set[str] | None = None, framed: bool = False):
    """`app` is the one app served at /; the hub (hub.py) passes None and routes /apps/<name>/ itself."""
    policy = POLICY.replace("frame-ancestors 'none'", "frame-ancestors 'self'") if framed else POLICY

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version, sys_version = "kodoku", ""
        timeout = 30
        secure_cookie = secure

        def route(self, path: str):
            """(the app this path is for, the path inside it), or (None, "") when no app answers it."""
            return (app, path) if app is not None else (None, "")

        def log_message(self, fmt, *args):  # request lines can hold personal data
            pass

        def _send(self, code: int, body: bytes, kind: str, extra: dict | None = None) -> None:
            self.send_response(code)
            for k, v in {"Content-Type": kind, "Content-Length": str(len(body)), "Cache-Control": "no-store",
                         "Content-Security-Policy": self.policy(), "X-Content-Type-Options": "nosniff",
                         "Referrer-Policy": "no-referrer", **(extra or {})}.items():
                self.send_header(k, v)
            if code >= 400:  # a refused body may not have been read; do not reuse this connection
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            self.wfile.write(body)

        def policy(self) -> str:
            return policy

        def _json(self, code: int, obj: dict, extra: dict | None = None) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8", "replace"),
                       "application/json; charset=utf-8", extra)

        def _host_ok(self) -> bool:
            return (self.headers.get("Host") or "").lower() in (hosts if hosts is not None else app.hosts)

        def _token(self) -> str:
            try:
                c = SimpleCookie(self.headers.get("Cookie") or "").get("kodoku")
            except CookieError:
                return ""
            return c.value if c else ""

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/health":  # hosts probe this by address, so it is open and says nothing
                return self._send(200, b"ok", "text/plain")
            if not self._host_ok():
                return self._json(400, {"error": "unknown host"})
            a, path = self.route(path)
            if a is None:
                return self._json(404, {"error": "not found"})
            if path in FILES:
                name, kind = FILES[path]
                return self._send(200, resources.files("kodoku").joinpath(f"web/{name}").read_bytes(), kind)
            if path not in ("/api/state", "/api/proposals"):
                return self._json(404, {"error": "not found"})
            if not a.signed_in(self._token()):
                return self._json(401, {"error": "sign in first"})
            try:
                self._json(200, a.state() if path == "/api/state" else a.proposals())
            except Exception as e:  # noqa: BLE001 - one bad request must not end the server
                obs.log("web request failed", 40, error=type(e).__name__)
                self._json(500, {"error": "the app could not answer"})

        def _body(self) -> bytes | None:
            """The request body, read before any answer: an answer sent over an unread body can reach the client
            as a reset connection instead of the refusal. None when it is too large to read."""
            try:
                n = int(self.headers.get("Content-Length") or "")
            except ValueError:
                n = -1
            return self.rfile.read(n) if 0 <= n <= MAX_BODY else None

        def _refused(self) -> bool:
            """Answers and returns True when the request comes from another host or another page."""
            if not self._host_ok():
                self._json(400, {"error": "unknown host"})
                return True
            origin = urlsplit(self.headers.get("Origin") or "")
            if self.headers.get("X-Kodoku") != "1" or origin.netloc.lower() != self.headers["Host"].lower():
                self._json(403, {"error": "this request did not come from the app's own page"})
                return True
            return False

        def do_POST(self):
            raw = self._body()
            if raw is None:
                return self._json(413, {"error": "the request is too large"})
            if self._refused():
                return
            a, path = self.route(urlsplit(self.path).path)
            if a is None:
                return self._json(404, {"error": "not found"})
            self._post(a, path, raw)

        def _post(self, a, path: str, raw: bytes):
            try:
                d = json.loads(raw)
                if not isinstance(d, dict):
                    raise ValueError("not an object")
                if path == "/api/login":
                    token = a.login(_text(d, "password", 500)) if a.password is not None else None
                    if token is None:
                        return self._json(403, {"error": "wrong password, or too many tries; wait a minute"})
                    cookie = f"kodoku={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_HOURS * 3600}"
                    return self._json(200, {"ok": True}, {"Set-Cookie": cookie + ("; Secure" if secure else "")})
                if not a.signed_in(self._token()):
                    return self._json(401, {"error": "sign in first"})
                confirmed = d.get("confirmed")
                if confirmed is not None and not isinstance(confirmed, str):
                    raise ValueError("confirmed must be text")
                if path == "/api/call":
                    if not isinstance(d.get("arguments"), dict):
                        raise ValueError("arguments must be an object")
                    out = a.call("call_tool", {"name": _text(d, "name", 120), "arguments": d["arguments"]}, confirmed)
                elif path == "/api/link":
                    out = a.call("pass_link", {"link": _text(d, "link", 70)}, confirmed)
                elif path == "/api/ask":
                    out = a.ask(_text(d, "question", 2000).strip() or "What can this app do?")
                elif path == "/api/decide":
                    out = a.decide(_text(d, "id", 80), _text(d, "sha", 80), d.get("yes") is True,
                                     _text(d, "by", 100), _text(d, "note", 1000))
                else:
                    return self._json(404, {"error": "not found"})
                self._json(200, out)
            except (ValueError, UnicodeDecodeError, RecursionError) as e:
                self._json(400, {"error": str(e)[:200] or "the request could not be read"})
            except Exception as e:  # noqa: BLE001 - one bad request must not end the server
                obs.log("web request failed", 40, error=type(e).__name__)
                self._json(500, {"error": "the app could not do that; nothing more was tried"})

    return Handler


def serve(run_dir: str | Path, host: str = "127.0.0.1", port: int = 8008, public_host: str | None = None,
          model=None) -> None:
    local = host in LOOPBACK
    password = os.environ.get("KODOKU_WEB_PASSWORD") or None
    if not local and (not password or len(password) < 10):
        raise ValueError("serving beyond this computer needs KODOKU_WEB_PASSWORD, at least 10 characters")
    if not local and not public_host:
        raise ValueError("serving beyond this computer needs --public-host, the name people open it by")
    hosts = {f"{h}:{port}" for h in LOOPBACK}
    if public_host:
        hosts |= {public_host.lower(), f"{public_host.lower()}:{port}"}
    app = App(run_dir, hosts, password, model)
    for t, why in app.gw.refused.items():
        print(f"refused {t}: {why}")
    srv = Server((host, port), handler_for(app, secure=not local))
    srv.daemon_threads = True
    print(f"the app is at http://{'127.0.0.1' if local else public_host}:{port}/ with "
          f"{len(app.gw.organs)} parts and {len(app.gw.links)} links; Ctrl+C stops it", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        app.gw.close()


EXPORT_FILES = ("contract.json", "impl.py", "test_organ.py", "raised.json", "burn.json", "brief.json")


def export_app(run_dir: str | Path, out: str | Path) -> list[str]:
    """Copy what the app needs to run, and nothing else, to a folder that can be committed: the approved plan, the
    raised parts and the link check. No dossiers (they quote the old projects' code), no records, no logs."""
    import shutil

    from .judge import plan_sha256, require_approved
    from .raising import verify_lock
    run_dir, out = Path(run_dir), Path(out)
    plan = require_approved(run_dir / "judge" / "plan.json")
    good = []
    for folder in sorted(p for p in (run_dir / "raise").iterdir() if p.is_dir()):
        ok, _ = verify_lock(folder)
        if ok is not None and ok["lock"].get("plan_sha256") == plan_sha256(plan):
            good.append(folder)
    if not good:
        raise ValueError("no raised part passed its lock check for the approved plan; there is nothing to export")
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"{out} is not empty; export to a new folder")
    (out / "judge").mkdir(parents=True, exist_ok=True)
    copied = ["run.json", "judge/plan.json", "judge/plan.md", "judge/relink.json", "raise/links.json"]
    copied += [f"raise/{f.name}/{n}" for f in good for n in EXPORT_FILES]
    done = []
    for rel in copied:
        if (run_dir / rel).is_file():
            (out / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(run_dir / rel, out / rel)
            done.append(rel)
    try:  # the jar, so the app can link to the dead projects it came from
        jar = Path(json.loads((run_dir / "run.json").read_text("utf-8")).get("jar") or "")
        if jar.is_file() and jar.suffix in (".yaml", ".yml"):
            shutil.copyfile(jar, out / "jar.yaml")
            done.append("jar.yaml")
    except (OSError, ValueError):
        pass
    (out / ".gitignore").write_text("live/\nheartbeat/\ntrace/\n", encoding="utf-8")
    return done
