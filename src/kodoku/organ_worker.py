"""Kodoku organ worker: runs one raised organ's implementation in its own process.

Started by isolation.OrganProcess as `python -I -S organ_worker.py <impl.py> <memory_bytes>`. Standard
library only, so it runs on the base interpreter with no site-packages. It holds no database and no
secrets: every store call is a message to the parent, which owns the real store.

Protocol, one JSON object per line. Parent to worker: {"op": "load"}, then {"op": "call", "tool", "args"}
and {"op": "store_result", "ok", "value" | "message"}. Worker to parent: {"op": "ready", "ok", "message"},
{"op": "store", "method", "params"} and {"op": "result", "ok", "value" | "kind", "message"}.

The implementation is loaded only after the parent has put this process under its limits and sent
"load", so no organ code runs before the limits apply.
"""

import importlib.util
import io
import json
import os
import queue
import sys
import threading


def main() -> int:
    proto_in, proto_out = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr      # prints from organ code must never reach the protocol
    sys.stdin = io.StringIO()    # and organ code cannot read the parent's messages
    impl_path, memory = sys.argv[1], int(sys.argv[2])

    def send(obj: dict) -> None:
        proto_out.write(json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8") + b"\n")
        proto_out.flush()

    # One thread always reads the parent's pipe. When it closes (the parent exited or crashed) the worker
    # ends at once, even while organ code is stuck in a loop and would never read again.
    inbox: queue.Queue = queue.Queue()

    def watch() -> None:
        for line in iter(proto_in.readline, b""):
            inbox.put(line)
        os._exit(0)

    threading.Thread(target=watch, daemon=True).start()

    def recv() -> dict:
        return json.loads(inbox.get())

    if recv().get("op") != "load":
        return 2
    if sys.platform != "win32":  # on Windows the parent's job object sets the limits
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        spec = importlib.util.spec_from_file_location("organ_impl", impl_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except Exception as e:  # noqa: BLE001
        send({"op": "ready", "ok": False, "message": f"impl did not load: {type(e).__name__}: {str(e)[:500]}"})
        return 3
    send({"op": "ready", "ok": True, "message": ""})

    class StoreProxy:
        """The organ's only state. Same methods as organ_runtime.Store; each one asks the parent."""

        def _ask(self, method, params):
            send({"op": "store", "method": method, "params": params})
            reply = recv()
            if reply.get("op") != "store_result":
                raise SystemExit(4)
            if not reply.get("ok"):
                raise TypeError(reply.get("message", "store call refused"))
            return reply.get("value")

        def put(self, entity, record):
            return self._ask("put", [entity, record])

        def get(self, entity, id):
            return self._ask("get", [entity, id])

        def all(self, entity):
            return self._ask("all", [entity])

        def find(self, entity, **equals):
            return self._ask("find", [entity, equals])

        def delete(self, entity, id):
            return self._ask("delete", [entity, id])

    store = StoreProxy()
    while True:
        msg = recv()
        if msg.get("op") != "call":
            return 5
        fn = getattr(mod, str(msg.get("tool")), None)
        if not callable(fn) or str(msg.get("tool")).startswith("_"):
            send({"op": "result", "ok": False, "kind": "error", "message": "no such tool in the implementation"})
            continue
        try:
            out = fn(store, **msg.get("args", {}))
        except ValueError as e:  # a broken rule, reported to the caller
            send({"op": "result", "ok": False, "kind": "rejected", "message": str(e)[:2000]})
            continue
        except TypeError as e:
            send({"op": "result", "ok": False, "kind": "error", "message": f"TypeError: {str(e)[:300]}"})
            continue
        except Exception as e:  # noqa: BLE001
            send({"op": "result", "ok": False, "kind": "error", "message": type(e).__name__})
            continue
        try:
            json.dumps(out, allow_nan=False)  # fail here, not half way through send
        except (TypeError, ValueError) as e:
            send({"op": "result", "ok": False, "kind": "error", "message": f"result is not JSON: {str(e)[:200]}"})
            continue
        send({"op": "result", "ok": True, "value": out})


if __name__ == "__main__":
    raise SystemExit(main())
