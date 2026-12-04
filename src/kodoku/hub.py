"""Kodoku's front door: every app it raised, each one working inside the page, and a form to raise a new one from
links to dead projects.

- Each app in `apps_root` (a folder holding judge/plan.json, as `kodoku export` writes it) is served at
  /apps/<name>/ by the same page and gateway as `kodoku web`, so it can do exactly what its gateway allows.
- Building costs money, so it is off unless the hub is started with builds on and an access code is set
  (KODOKU_BUILD_CODE). With builds off the form still shows, and says how to build on one's own computer.
- Served beyond this computer it needs either KODOKU_WEB_PASSWORD or KODOKU_PUBLIC_DEMO=1. A public demo has no
  sign-in: its records are made up, live only until the server restarts, and the page says so.
"""

from __future__ import annotations

import hmac
import json
import os
import re
import threading
from importlib import resources
from pathlib import Path
from urllib.parse import urlsplit

from . import obs
from .build import STAGES, BuildError, Builds
from .web import LOOPBACK, POLICY, App, Server, _text, handler_for

HUB_FILES = {"/": ("hub.html", "text/html; charset=utf-8"), "/hub.js": ("hub.js", "text/javascript; charset=utf-8"),
             "/hub.css": ("hub.css", "text/css; charset=utf-8")}
HUB_POLICY = POLICY.replace("default-src 'none';", "default-src 'none'; frame-src 'self';")
APP_PATH = re.compile(r"^/apps/([a-z0-9][a-z0-9-]{0,80})(/.*)$")


def app_names(apps_root: Path) -> list[str]:
    if (apps_root / "judge" / "plan.json").is_file():  # one app folder given directly: named by its field
        try:
            field = str(json.loads((apps_root / "judge" / "plan.json").read_text("utf-8")).get("jar") or "")
        except (OSError, ValueError):
            field = ""
        return [field if re.fullmatch(r"[a-z0-9][a-z0-9-]{0,80}", field) else "app"]
    return sorted(p.name for p in apps_root.iterdir() if (p / "judge" / "plan.json").is_file()) \
        if apps_root.is_dir() else []


class Hub:
    def __init__(self, apps_root: str | Path, hosts: set[str], password: str | None, public_demo: bool = False,
                 builds: Builds | None = None, build_code: str | None = None):
        self.apps_root = Path(apps_root)
        self.single = (self.apps_root / "judge" / "plan.json").is_file()
        self.hosts, self.password, self.public_demo = hosts, password, public_demo
        self.builds, self.build_code = builds, build_code
        self.apps: dict[str, App] = {}
        self.lock = threading.Lock()
        self.wrong: list[float] = []

    def folder(self, name: str) -> Path:
        return self.apps_root if self.single else self.apps_root / name

    def app(self, name: str) -> App | None:
        if name not in app_names(self.apps_root):
            return None
        with self.lock:
            if name not in self.apps:
                self.apps[name] = App(self.folder(name), self.hosts, self.password)
                if self.public_demo:
                    load_sample(self.apps[name])
            return self.apps[name]

    def close(self) -> None:
        for a in self.apps.values():
            a.gw.close()

    def overview(self) -> dict:
        out = []
        for name in app_names(self.apps_root):
            folder = self.folder(name)
            try:
                plan = json.loads((folder / "judge" / "plan.json").read_text("utf-8"))
                run = json.loads((folder / "run.json").read_text("utf-8")) if (folder / "run.json").is_file() else {}
                links = json.loads((folder / "raise" / "links.json").read_text("utf-8")) \
                    if (folder / "raise" / "links.json").is_file() else {"links": []}
            except (OSError, ValueError):
                continue
            raised = sorted(p.parent.name for p in (folder / "raise").glob("*/raised.json"))
            repos = {o["id"]: o.get("repo", "") for o in _jar_organs(folder, run)}
            out.append({"name": name, "field": plan.get("jar") or run.get("field", ""), "parts": raised,
                        "links_joined": sum(1 for x in links.get("links", []) if x.get("ok")),
                        "projects": [{"organ": o["organ"], "fate": o["fate"], "into": o.get("into"),
                                      "repo": repos.get(o["organ"], "")} for o in plan.get("organs", [])]})
        return {"apps": out, "public_demo": self.public_demo, "builds": self.builds is not None and bool(self.build_code),
                "stages": [{"name": n, "what": w} for n, w in STAGES],
                "build_list": [_public(b) for b in self.builds.all()[:10]] if self.builds else []}

    def code_ok(self, code: str) -> bool:
        import time
        with self.lock:
            t = time.monotonic()
            self.wrong = [x for x in self.wrong if t - x < 60]
            if len(self.wrong) >= 10:
                return False
            ok = bool(self.build_code) and hmac.compare_digest(code.encode("utf-8"), self.build_code.encode("utf-8"))
            if not ok:
                self.wrong.append(t)
            return ok


def load_sample(app: App) -> list[str]:
    """Made-up records from the app's sample.json, through the parts' own tools, once per store. Returns what
    could not be loaded (a part not served, a record a tool refused); the demo works without them."""
    path, mark = app.run_dir / "sample.json", app.run_dir / "live" / "sample-loaded"
    if not path.is_file() or mark.exists():
        return []
    problems = []
    try:
        calls = json.loads(path.read_text("utf-8"))["calls"]
    except (OSError, ValueError, KeyError) as e:
        return [f"sample.json could not be read: {e}"]
    named: dict[str, dict] = {}  # a call's result kept under its "as" name, for later calls to refer to
    for c in calls:
        organ = app.gw.organs.get(c.get("part", ""))
        if organ is None:
            problems.append(f"{c.get('part')} is not served")
            continue
        try:
            args = _fill(c["arguments"], named)
            out = organ.call(c["tool"], **args)
            if c.get("as") and isinstance(out, dict):
                named[str(c["as"])] = out
            app.gw.audit(f"{c['part']}__{c['tool']}", args, "ok sample data loaded by the server")
        except Exception as e:  # noqa: BLE001 - a refused sample record is reported, not fatal
            problems.append(f"{c['part']}.{c['tool']}: {str(e)[:200]}")
    mark.write_text(json.dumps({"problems": problems}), encoding="utf-8")
    for p in problems:
        obs.log("sample record not loaded", 30, problem=p)
    return problems


def _fill(value, named: dict[str, dict]):
    """A whole string "${name.field}" becomes that field of the result kept as name: tools make their own ids, so a
    sample record can only point at another one this way. An unknown name or field is an error for that call."""
    if isinstance(value, str):
        m = re.fullmatch(r"\$\{([A-Za-z0-9_-]+)\.([A-Za-z0-9_-]+)\}", value)
        if not m:
            return value
        if m.group(1) not in named or m.group(2) not in named[m.group(1)]:
            raise ValueError(f"{value} names no earlier result")
        return named[m.group(1)][m.group(2)]
    if isinstance(value, list):
        return [_fill(v, named) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, named) for k, v in value.items()}
    return value


def _jar_organs(folder: Path, run: dict) -> list[dict]:
    """The jar's projects with their repos: from the run's copy of the jar when there is one."""
    import yaml
    for p in (folder / "jar.yaml", Path(run.get("jar") or "missing.yaml")):
        try:
            if p.is_file():
                return list((yaml.safe_load(p.read_text("utf-8")) or {}).get("organs") or [])
        except (OSError, ValueError, yaml.YAMLError):
            pass
    return []


def _public(b: dict) -> dict:
    return {k: b[k] for k in ("id", "field", "links", "started", "state", "stage", "done", "problem", "log", "spent",
                              "cap", "unit", "app", "waiting", "ended")}


def hub_handler(hub: Hub, secure: bool):
    Base = handler_for(None, secure, hosts=hub.hosts, framed=True)

    class Handler(Base):
        def route(self, path):
            m = APP_PATH.match(path)
            if not m:
                return None, ""
            return hub.app(m.group(1)), m.group(2)

        def policy(self):
            return HUB_POLICY if urlsplit(self.path).path in HUB_FILES else super().policy()

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/health" or not self._host_ok():
                return super().do_GET()
            if path in HUB_FILES:
                name, kind = HUB_FILES[path]
                return self._send(200, resources.files("kodoku").joinpath(f"web/{name}").read_bytes(), kind)
            m = re.fullmatch(r"/apps/([a-z0-9][a-z0-9-]{0,80})", path)
            if m:  # the page's own files are relative to the folder
                return self._send(308, b"", "text/plain", {"Location": path + "/"})
            if path == "/api/hub":
                return self._json(200, hub.overview())
            m = re.fullmatch(r"/api/builds/([a-z0-9-]{1,40})", path)
            if m:
                if hub.builds is None:
                    return self._json(404, {"error": "builds are off here"})
                try:
                    return self._json(200, _public(hub.builds.get(m.group(1))))
                except BuildError as e:
                    return self._json(404, {"error": str(e)})
            return super().do_GET()

        def do_POST(self):
            path = urlsplit(self.path).path
            if path not in ("/api/build", "/api/build/approve"):
                return super().do_POST()
            raw = self._body()
            if raw is None:
                return self._json(413, {"error": "the request is too large"})
            if self._refused():
                return
            try:
                d = json.loads(raw)
                if not isinstance(d, dict):
                    raise ValueError("not an object")
                if hub.builds is None or not hub.build_code:
                    return self._json(403, {"error": "building is off on this server, because a build spends money; "
                                                     "run Kodoku on your own computer to build (see the README)"})
                if not hub.code_ok(_text(d, "code", 200)):
                    return self._json(403, {"error": "wrong access code, or too many tries; wait a minute"})
                if path == "/api/build":
                    links = d.get("links")
                    if not isinstance(links, list) or not all(isinstance(x, str) for x in links):
                        raise ValueError("links must be a list of text")
                    return self._json(200, _public(hub.builds.start(_text(d, "field", 60), [x[:500] for x in links[:20]])))
                return self._json(200, _public(hub.builds.approve(_text(d, "id", 40), _text(d, "by", 100))))
            except BuildError as e:
                self._json(400, {"error": str(e)})
            except (ValueError, UnicodeDecodeError, RecursionError) as e:
                self._json(400, {"error": str(e)[:200] or "the request could not be read"})
            except Exception as e:  # noqa: BLE001 - one bad request must not end the server
                obs.log("hub request failed", 40, error=type(e).__name__)
                self._json(500, {"error": "the hub could not do that"})

    return Handler


def serve_hub(apps_root: str | Path, host: str = "127.0.0.1", port: int = 8008, public_host: str | None = None,
              builds_root: str | Path | None = None, model_args: list[str] | None = None, cap: float = 0.0) -> None:
    local = host in LOOPBACK
    password = os.environ.get("KODOKU_WEB_PASSWORD") or None
    public_demo = os.environ.get("KODOKU_PUBLIC_DEMO") == "1"
    if not local and not public_demo and (not password or len(password) < 10):
        raise ValueError("serving beyond this computer needs KODOKU_WEB_PASSWORD (at least 10 characters), "
                         "or KODOKU_PUBLIC_DEMO=1 for an open demo of made-up records")
    if not local and not public_host:
        raise ValueError("serving beyond this computer needs --public-host, the name people open it by")
    if public_demo:
        password = None
    hosts = {f"{h}:{port}" for h in LOOPBACK}
    if public_host:
        hosts |= {public_host.lower(), f"{public_host.lower()}:{port}"}
    code = os.environ.get("KODOKU_BUILD_CODE") or None
    builds = None
    if builds_root is not None:
        if not code or len(code) < 8:
            raise ValueError("builds need KODOKU_BUILD_CODE, at least 8 characters, so only people you give it to "
                             "can spend on a build")
        if cap <= 0:
            raise ValueError("builds need --cap: the most one build may spend (Kiro credits on kiro, else US dollars)")
        apps_root = Path(apps_root)
        if (apps_root / "judge" / "plan.json").is_file():
            raise ValueError("builds add apps next to each other: give a folder of apps, not one app")
        apps_root.mkdir(parents=True, exist_ok=True)
        builds = Builds(builds_root, apps_root, model_args or [], cap)
    hub = Hub(apps_root, hosts, password, public_demo, builds, code)

    def warm() -> None:  # start every app's parts now, so the first visitor does not wait for them
        for name in app_names(Path(apps_root)):
            try:
                hub.app(name)
            except Exception as e:  # noqa: BLE001 - the app then starts on its first visit instead
                obs.log("app did not start early", 30, app=name, error=type(e).__name__)
    threading.Thread(target=warm, daemon=True).start()
    srv = Server((host, port), hub_handler(hub, secure=not local))
    srv.daemon_threads = True
    print(f"Kodoku is at http://{'127.0.0.1' if local else public_host}:{port}/ with "
          f"{len(app_names(Path(apps_root)))} app(s); builds {'on' if builds else 'off'}; Ctrl+C stops it", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        hub.close()
