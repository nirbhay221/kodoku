import json

import anyio
import pytest
from mcp import Client

from kodoku.mcp_server import build_server, pinned_lock, tool_lock

from test_judge import DOSSIERS, _write_json  # noqa: F401  (reuse the fixture dossiers)

RUN = "20261121T000000Z"


@pytest.fixture
def runs(tmp_path):
    root = tmp_path / "runs"
    r = root / RUN
    r.mkdir(parents=True)
    for organ, d in DOSSIERS.items():
        (r / organ).mkdir()
        _write_json(r / organ / "dossier.json", d)
    _write_json(r / "run.json", {"run_id": RUN, "field": "crisis-test",
                                 "organs": [{"id": o, "status": d["status"]} for o, d in DOSSIERS.items()]})
    (tmp_path / "secret.json").write_text('{"x": 1}', encoding="utf-8")
    return root


def call(server, name, args):
    async def go():
        async with Client(server) as c:
            return await c.call_tool(name, args)
    return anyio.run(go)


def test_tools_are_read_only_and_pinned(runs):
    server = build_server(runs)

    async def go():
        async with Client(server) as c:
            return await c.list_tools()
    tools = anyio.run(go).tools
    assert {t.name for t in tools} == {"list_runs", "get_dossier", "get_item", "search_items", "get_plan"}
    for t in tools:
        assert t.annotations.read_only_hint is True and t.annotations.destructive_hint is False
    # A changed description or schema is a new, unapproved tool: update the lock file on purpose.
    assert anyio.run(tool_lock, server) == pinned_lock()


def test_reading_dossiers(runs):
    s = build_server(runs)
    r = call(s, "list_runs", {})
    assert not r.is_error and r.structured_content["result"][0]["run"] == RUN
    r = call(s, "get_dossier", {"run": RUN, "organ": "finder"})
    assert r.structured_content["counts"]["rules"] == 2
    r = call(s, "get_item", {"run": RUN, "item_id": "HOSPITAL-E-001"})
    assert r.structured_content["organ"] == "hospital" and r.structured_content["sources"]
    r = call(s, "search_items", {"run": RUN, "text": "MERGE"})
    assert [h["id"] for h in r.structured_content["result"]] == ["FINDER-R-001"]


@pytest.mark.parametrize("name, args", [
    ("get_dossier", {"run": "../" + RUN, "organ": "finder"}),
    ("get_dossier", {"run": RUN, "organ": "../../secret"}),
    ("get_dossier", {"run": RUN, "organ": "FINDER"}),
    ("get_dossier", {"run": RUN, "organ": "nope"}),
    ("get_dossier", {"run": "20991231T000000Z", "organ": "finder"}),
    ("get_item", {"run": RUN, "item_id": "x' OR 1=1"}),
    ("search_items", {"run": RUN, "text": "a", "kind": "rules"}),
    ("search_items", {"run": RUN, "text": "merge", "kind": "secrets"}),
    ("search_items", {"run": RUN, "text": "merge", "limit": 100000}),
    ("get_plan", {"run": RUN}),
])
def test_bad_input_is_refused_and_audited(runs, name, args):
    s = build_server(runs)
    r = call(s, name, args)
    assert r.is_error
    log = [json.loads(x) for x in (runs / ".audit" / "mcp.jsonl").read_text(encoding="utf-8").splitlines()]
    assert log[-1]["tool"] == name and log[-1]["result"].startswith(("refused", "error"))
    assert log[-1]["who"] == "stdio-local"


def test_successful_calls_are_audited(runs):
    s = build_server(runs)
    call(s, "get_dossier", {"run": RUN, "organ": "finder"})
    log = [json.loads(x) for x in (runs / ".audit" / "mcp.jsonl").read_text(encoding="utf-8").splitlines()]
    assert log[-1]["result"] == "ok" and log[-1]["args"] == {"run": RUN, "organ": "finder"}


def test_stdio_server_starts_and_answers(runs):
    import sys
    from mcp import StdioServerParameters

    params = StdioServerParameters(command=sys.executable, args=["-m", "kodoku.cli", "mcp", "--runs", str(runs)])

    async def go():
        async with Client(params) as c:
            return await c.call_tool("get_dossier", {"run": RUN, "organ": "hospital"})
    r = anyio.run(go)
    assert not r.is_error and r.structured_content["counts"]["rules"] == 1


def test_cli_refuses_missing_runs_folder(tmp_path, capsys):
    from kodoku.cli import main
    assert main(["mcp", "--runs", str(tmp_path / "nope")]) == 2
