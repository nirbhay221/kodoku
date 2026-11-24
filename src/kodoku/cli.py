"""Command line.

    kodoku drain jar/crisis.yaml                 deterministic stages only (no model, no cost)
    kodoku drain jar/crisis.yaml --assess        plus one assessor agent per organ
    kodoku judge runs/<run>                      draft a fusion plan, critic rounds, then wait for a person
    kodoku answer runs/<run> --by NAME --approve | --reject | --revise NOTE | --edits FILE
    kodoku mcp --runs runs                       read-only MCP server over stdio
    kodoku raise runs/<run>                      contract, spec tests and code per target; Burn gates each one
    kodoku gateway runs/<run>                    the fused app: every raised organ behind one MCP server (stdio)
    kodoku ask runs/<run> "QUESTION"             the assistant answers through the gateway
    kodoku heartbeat runs/<run>                  re-check locks, spec tests, MCP version and dependencies

Models: --provider anthropic (ANTHROPIC_API_KEY or an `ant auth login` profile) or bedrock (AWS_REGION
and AWS credentials). Defaults can come from KODOKU_PROVIDER, KODOKU_MODEL and KODOKU_EFFORT.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .jar import JarError


def _model_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--provider", choices=["anthropic", "bedrock"], default=None)
    p.add_argument("--model", default=None)
    p.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"], default=None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kodoku")
    sub = parser.add_subparsers(dest="command", required=True)

    drain = sub.add_parser("drain", help="fetch, license-check, index and scan every organ, then assess it")
    drain.add_argument("jar")
    drain.add_argument("--out", default="runs")
    drain.add_argument("--cache", default=".kodoku-cache")
    drain.add_argument("--workers", type=int, default=4)
    drain.add_argument("--osv-scanner", default=None)
    drain.add_argument("--assess", action="store_true", help="run the assessor agent (calls a model; costs money)")
    drain.add_argument("--history", action="store_true", help="fetch full git history for history facts (slower)")
    drain.add_argument("--assess-minutes", type=float, default=20.0, help="time budget per organ per round")
    drain.add_argument("--assess-turns", type=int, default=60, help="model turns per organ per round")
    _model_args(drain)

    judge = sub.add_parser("judge", help="draft a fusion plan for a run and wait for a person to answer")
    judge.add_argument("run_dir")
    judge.add_argument("--baseline", default=".kiro/steering/security.md")
    judge.add_argument("--restart", action="store_true", help="discard an existing Judge run in this folder")
    _model_args(judge)

    ans = sub.add_parser("answer", help="approve, reject, edit or send back a waiting plan")
    ans.add_argument("run_dir")
    ans.add_argument("--by", required=True)
    act = ans.add_mutually_exclusive_group(required=True)
    act.add_argument("--approve", action="store_true")
    act.add_argument("--reject", action="store_true")
    act.add_argument("--revise", metavar="NOTE")
    act.add_argument("--edits", metavar="FILE", help="JSON list of edits")
    ans.add_argument("--note", default="")
    _model_args(ans)

    mcp = sub.add_parser("mcp", help="serve dossiers and plans read-only over MCP (stdio)")
    mcp.add_argument("--runs", default="runs")
    mcp.add_argument("--print-lock", action="store_true", help="print the tool description hashes and exit")

    rai = sub.add_parser("raise", help="raise every target of an approved plan; Burn gates each one")
    rai.add_argument("run_dir")
    rai.add_argument("--only", nargs="*", default=None, help="raise only these targets")
    rai.add_argument("--workers", type=int, default=2)
    rai.add_argument("--turns", type=int, default=40, help="model turns per agent")
    rai.add_argument("--minutes", type=float, default=20.0, help="time budget per agent")
    rai.add_argument("--mutants", type=int, default=20)
    rai.add_argument("--threshold", type=float, default=0.5, help="mutation score a target needs to pass")
    rai.add_argument("--restart", action="store_true", help="discard targets already raised in this run")
    _model_args(rai)

    gw = sub.add_parser("gateway", help="serve the fused app over MCP (stdio)")
    gw.add_argument("run_dir")

    ask = sub.add_parser("ask", help="ask the app's assistant a question")
    ask.add_argument("run_dir")
    ask.add_argument("question")
    _model_args(ask)

    hb = sub.add_parser("heartbeat", help="re-check every raised target and scan dependencies (no model)")
    hb.add_argument("run_dir")
    hb.add_argument("--osv-scanner", default=None)
    hb.add_argument("--no-scan", action="store_true", help="skip the dependency scan (CI scans separately)")
    hb.add_argument("--write-ci", metavar="REPO_ROOT", default=None,
                    help="also write .github/workflows/heartbeat.yml and renovate.json there")

    parser.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"],
                        help="JSON log lines go to stderr; stdout stays clean for MCP")
    args = parser.parse_args(argv)
    handlers = {"drain": _drain, "judge": _judge, "answer": _answer, "mcp": _mcp, "raise": _raise,
                "gateway": _gateway, "ask": _ask, "heartbeat": _heartbeat}
    from . import obs
    obs.setup_logging(args.log_level)
    run_dir = getattr(args, "run_dir", None)
    if run_dir is not None and args.command in ("gateway", "ask", "heartbeat"):
        run_dir = str(_resolve_run(run_dir))
    if run_dir is not None and not Path(run_dir).is_dir():
        run_dir = None  # the command reports the missing folder itself; no trace folder is made for it
    obs.start_trace(args.command, run_dir)  # drain names its run folder later (obs.trace_to)
    with obs.bind(command=args.command, run=Path(run_dir).name if run_dir else None), \
            obs.span(f"kodoku {args.command}", **{"kodoku.command": args.command}) as sp:
        obs.log("command started")
        try:
            code = handlers[args.command](args)
        except Exception as e:
            obs.log("command failed", 40, error=f"{type(e).__name__}: {str(e)[:300]}")
            raise
        finally:
            obs.flush()
        obs.set_attrs(sp, **{"kodoku.exit_code": code})
        obs.log("command finished", exit_code=code)
    obs.flush()
    return code


def _model(args):
    from .llm import from_env
    return from_env(args.provider, args.model, args.effort)


def _drain(args) -> int:
    from .agent import Budget
    from .drain import run_drain
    from .deps import find_scanner

    if args.osv_scanner and find_scanner(args.osv_scanner) is None:
        print(f"osv-scanner not found at {args.osv_scanner}", file=sys.stderr)
        return 2
    model = _model(args) if args.assess else None
    budget = Budget(max_turns=args.assess_turns, max_seconds=args.assess_minutes * 60)
    try:
        out = run_drain(args.jar, args.out, args.cache, args.workers, scanner=args.osv_scanner,
                        model=model, budget=budget, history=args.history)
    except JarError as e:
        print(e, file=sys.stderr)
        return 2
    from . import obs
    obs.trace_to(out, "drain")
    run = json.loads((out / "run.json").read_text(encoding="utf-8"))
    print(f"run written to {out}")
    for o in run["organs"]:
        print(f"  {o['id']:<16} {o['status']:<12} rules {o.get('rules', 0):<4} {o['commit'] or '-'}")
    return 0


def _print_summary(s: dict) -> None:
    if s["failure"]:
        print(f"Judge failed: {s['failure']}")
        return
    print(f"plan: {s['plan']} ({s['status']})")
    for e in s["check_errors"]:
        print(f"  blocks approval: {e}")
    if s["waiting_for_human"]:
        p = s["prompt"]
        if p.get("last_error"):
            print(f"  last answer not accepted: {p['last_error']}")
        if p.get("unresolved_objections"):
            print(f"  unresolved objections: {', '.join(p['unresolved_objections'])}")
        print("  waiting for a person: kodoku answer <run> --by NAME --approve | --reject | --revise NOTE | --edits FILE")


def _judge(args) -> int:
    from .judge import JudgeError, run_judge
    try:
        s = run_judge(args.run_dir, _model(args), args.baseline, restart=args.restart)
    except JudgeError as e:
        print(e, file=sys.stderr)
        return 2
    _print_summary(s)
    return 0 if not s["failure"] else 1


def _answer(args) -> int:
    from .judge import JudgeError, answer_judge
    answer: dict = {"by": args.by, "note": args.note}
    model = None
    if args.approve:
        answer["action"] = "approve"
    elif args.reject:
        answer["action"] = "reject"
    elif args.revise:
        answer.update(action="revise", note=args.revise)
        model = _model(args)
    else:
        try:
            answer.update(action="edit", edits=json.loads(Path(args.edits).read_text(encoding="utf-8")))
        except (OSError, ValueError) as e:
            print(f"cannot read edits: {e}", file=sys.stderr)
            return 2
    try:
        s = answer_judge(args.run_dir, answer, model)
    except JudgeError as e:
        print(e, file=sys.stderr)
        return 2
    _print_summary(s)
    return 0


def _mcp(args) -> int:
    from .mcp_server import build_server, tool_lock
    root = Path(args.runs)
    if not root.is_dir():
        print(f"runs folder {root} not found", file=sys.stderr)
        return 2
    server = build_server(root)
    if args.print_lock:
        import anyio
        print(json.dumps(anyio.run(tool_lock, server), indent=2))
        return 0
    server.run("stdio")
    return 0


def _resolve_run(path: str) -> Path:
    """A run folder, or a runs folder: then the newest run that has something raised."""
    p = Path(path)
    if (p / "run.json").exists() or not p.is_dir():
        return p
    runs = sorted(c for c in p.iterdir() if (c / "run.json").exists() and (c / "raise").is_dir())
    return runs[-1] if runs else p


def _raise(args) -> int:
    from .agent import Budget
    from .raising import RaiseError, run_raise
    try:
        res = run_raise(args.run_dir, _model(args), Budget(max_turns=args.turns, max_seconds=args.minutes * 60),
                        only=args.only, workers=args.workers, mutant_limit=args.mutants, threshold=args.threshold,
                        restart=args.restart)
    except RaiseError as e:
        print(e, file=sys.stderr)
        return 2
    for r in res:
        score = "-" if r["mutation_score"] is None else f"{r['mutation_score']:.2f}"
        print(f"  {r['target']:<20} {'raised' if r['passed'] else 'burned':<8} mutation {score:<5} {r['reason']}")
    return 0 if all(r["passed"] for r in res) else 1


def _gateway(args) -> int:
    run_dir = _resolve_run(args.run_dir)
    import anyio
    from mcp.server.stdio import stdio_server
    from .fuse import open_app, serve_gateway
    try:
        gw = open_app(run_dir, who="stdio-local")
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        return 2
    for t, why in gw.refused.items():
        print(f"refused {t}: {why}", file=sys.stderr)
    server = serve_gateway(gw)

    async def run() -> None:
        async with stdio_server() as (r, w):
            await server.run(r, w, server.create_initialization_options())

    anyio.run(run)
    return 0


def _ask(args) -> int:
    run_dir = _resolve_run(args.run_dir)
    from .fuse import open_app
    from .live import ask, save_answer, terminal_confirm
    try:
        gw = open_app(run_dir, who="kodoku-ask")
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        return 2
    if not gw.organs:
        print("no raised organ passed its lock check; nothing to ask", file=sys.stderr)
        return 2
    res = ask(gw, _model(args), args.question, terminal_confirm)
    save_answer(run_dir, args.question, res)
    if res.answer is None:
        print(f"no answer: {res.outcome}: {res.detail}", file=sys.stderr)
        return 1
    print(res.answer)
    print()
    print(f"(used: {', '.join(res.used_tools) or 'nothing'})")
    return 0


def _heartbeat(args) -> int:
    run_dir = _resolve_run(args.run_dir)
    from .deps import find_scanner
    from .heartbeat import beat, write_ci
    scanner = None if args.no_scan else find_scanner(args.osv_scanner)
    if args.osv_scanner and not args.no_scan and scanner is None:
        print(f"osv-scanner not found at {args.osv_scanner}", file=sys.stderr)
        return 2
    try:
        rep = beat(run_dir, scanner, scan=not args.no_scan)
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        return 2
    for t in rep["targets"]:
        print(f"  {t['target']:<20} {'alive' if t['ok'] else 'sick':<6} {'; '.join(t['problems'])}")
    env = rep["environment"]
    print(f"  dependencies: {env['outcome']}, {len(env['vulnerabilities'])} known vulnerabilities {env['detail']}")
    chain = rep["audit"]
    print(f"  audit log: {chain['lines']} lines, " + ("chain intact" if chain["ok"] else
          f"BROKEN at line {chain['first_bad_line']}: {chain['reason']}"))
    if args.write_ci:
        for f in write_ci(args.write_ci, str(run_dir).replace("\\", "/")):
            print(f"wrote {f}")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
