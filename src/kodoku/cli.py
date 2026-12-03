"""Command line.

    kodoku drain jar/crisis.yaml                 deterministic stages only (no model, no cost)
    kodoku drain jar/crisis.yaml --assess        plus one assessor agent per organ
    kodoku judge runs/<run>                      draft a fusion plan, critic rounds, then wait for a person
    kodoku answer runs/<run> --by NAME --approve | --reject | --revise NOTE | --edits FILE
    kodoku mcp --runs runs                       read-only MCP server over stdio
    kodoku raise runs/<run>                      contract, spec tests and code per target; Burn gates each one
    kodoku links runs/<run>                      check that linked targets can hand records to each other
    kodoku gateway runs/<run>                    the fused app: every raised organ behind one MCP server (stdio)
    kodoku web runs/<run> [--ask]                the fused app as a web page, on this computer
    kodoku export runs/<run> app                 copy what the app needs to a folder that can be committed
    kodoku ask runs/<run> "QUESTION"             the assistant answers through the gateway
    kodoku heartbeat runs/<run>                  re-check locks, spec tests, MCP version and dependencies
    kodoku automate runs/<run> [--every MIN]     AI jobs read the app and queue proposed changes (never make them)
    kodoku review runs/<run> [--approve ID | --reject ID --note WHY] --by NAME   a person decides each proposal

Models: --provider anthropic (ANTHROPIC_API_KEY or an `ant auth login` profile), bedrock (AWS_REGION
and AWS credentials) or kiro (the Kiro CLI on your own `kiro-cli login`, paid from your Kiro credits). Defaults can come from KODOKU_PROVIDER, KODOKU_MODEL and KODOKU_EFFORT.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .jar import JarError


def _model_args(p: argparse.ArgumentParser, minutes: bool = True) -> None:
    p.add_argument("--provider", choices=["anthropic", "bedrock", "kiro"], default=None)
    p.add_argument("--model", default=None)
    p.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"], default=None)
    if minutes:
        p.add_argument("--minutes", type=float, default=None,
                       help=f"time budget per agent (default {API_MINUTES:g} on an API, {KIRO_MINUTES:g} on Kiro)")


API_MINUTES, KIRO_MINUTES = 20.0, 240.0  # one Kiro reply took 4 to 30 minutes on a Judge prompt


def _seconds(args, api_minutes: float = API_MINUTES) -> float:
    """An agent's time budget: --minutes if given, else a default that fits the backend."""
    if getattr(args, "minutes", None):
        return args.minutes * 60
    provider = (args.provider or os.environ.get("KODOKU_PROVIDER") or "anthropic").lower()
    return (KIRO_MINUTES if provider == "kiro" else api_minutes) * 60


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
    drain.add_argument("--assess-minutes", type=float, default=None,
                       help="time budget per organ per round (default 20 on an API, 240 on Kiro)")
    drain.add_argument("--assess-turns", type=int, default=60, help="model turns per organ per round")
    drain.add_argument("--base-run", default=None, metavar="RUN_DIR",
                       help="reuse the checked findings of this earlier run for organs that did not change (no cost)")
    drain.add_argument("--check-claims", action="store_true",
                       help="have a second reader judge each rule against its code (calls a model; costs money)")
    drain.add_argument("--only", nargs="+", action="extend", metavar="ORGAN", help="drain only these organs of the jar")
    drain.add_argument("--folder", action="append", default=[], metavar="PREFIX",
                       help="send the second look only to missed folders that start with this (repeatable)")
    drain.add_argument("--no-second-look", action="store_true",
                       help="do not send an assessor to code folders no finding cites")
    _model_args(drain, minutes=False)  # --assess-minutes

    judge = sub.add_parser("judge", help="draft a fusion plan for a run and wait for a person to answer")
    judge.add_argument("run_dir")
    judge.add_argument("--baseline", default=".kiro/steering/security.md")
    judge.add_argument("--restart", action="store_true", help="discard an existing Judge run in this folder")
    judge.add_argument("--turns", type=int, default=40, help="model turns per agent (on Kiro, three tool calls each)")
    judge.add_argument("--auto-approve", action="store_true",
                       help="approve the plan by policy when code checks, the critic and the loss check have nothing "
                            "open; otherwise it waits for a person as usual")
    judge.add_argument("--rounds", type=int, default=3, help="critic rounds before the plan goes to a person")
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
    ans.add_argument("--turns", type=int, default=40, help="model turns per agent (on Kiro, three tool calls each)")
    _model_args(ans)

    mcp = sub.add_parser("mcp", help="serve dossiers and plans read-only over MCP (stdio)")
    mcp.add_argument("--runs", default="runs")
    mcp.add_argument("--print-lock", action="store_true", help="print the tool description hashes and exit")

    rai = sub.add_parser("raise", help="raise every target of an approved plan; Burn gates each one")
    rai.add_argument("run_dir")
    rai.add_argument("--only", nargs="+", action="extend", default=None, help="raise only these targets (repeatable)")
    rai.add_argument("--workers", type=int, default=2)
    rai.add_argument("--turns", type=int, default=40, help="model turns per agent")
    rai.add_argument("--minutes", type=float, default=None, help="time budget per agent (default 20 on an API, 240 on Kiro)")
    rai.add_argument("--mutants", type=int, default=40)
    rai.add_argument("--threshold", type=float, default=0.5, help="mutation score a target needs to pass")
    rai.add_argument("--restart", action="store_true", help="discard targets already raised in this run")
    _model_args(rai, minutes=False)  # its own --minutes

    lk = sub.add_parser("links", help="check every link of the approved plan between raised targets (no model)")
    lk.add_argument("run_dir")
    lk.add_argument("--samples", type=int, default=40, help="records generated per link")

    gw = sub.add_parser("gateway", help="serve the fused app over MCP (stdio)")
    gw.add_argument("run_dir")
    gw.add_argument("--ai", action="store_true", help="let bridges with an AI part extract words (calls a model)")
    _model_args(gw)

    rl = sub.add_parser("relink", help="after Burn: propose bridges between the parts that passed, or approve them")
    rl.add_argument("run_dir")
    rl.add_argument("--approve", action="store_true", help="approve the waiting bridges (no model)")
    rl.add_argument("--by", default="", help="who approves")
    _model_args(rl)

    web = sub.add_parser("web", help="serve the fused app as a web page")
    web.add_argument("run_dir")
    web.add_argument("--host", default="127.0.0.1", help="beyond this computer it needs KODOKU_WEB_PASSWORD")
    web.add_argument("--port", type=int, default=int(os.environ.get("PORT") or 8008))
    web.add_argument("--public-host", default=os.environ.get("KODOKU_PUBLIC_HOST"),
                     help="the host name people open it by")
    web.add_argument("--ask", action="store_true", help="allow questions in words (calls a model; costs money)")
    _model_args(web)

    hub = sub.add_parser("hub", help="Kodoku's front door: every raised app in one page, and a form to raise a new one")
    hub.add_argument("apps", help="a folder of exported apps (or one app folder)")
    hub.add_argument("--host", default="127.0.0.1",
                     help="beyond this computer it needs KODOKU_WEB_PASSWORD or KODOKU_PUBLIC_DEMO=1")
    hub.add_argument("--port", type=int, default=int(os.environ.get("PORT") or 8008))
    hub.add_argument("--public-host", default=os.environ.get("KODOKU_PUBLIC_HOST") or os.environ.get("RENDER_EXTERNAL_HOSTNAME"),
                     help="the host name people open it by")
    hub.add_argument("--builds", default=None, metavar="FOLDER",
                     help="allow builds from the page, kept in this folder (needs KODOKU_BUILD_CODE and --cap; costs money)")
    hub.add_argument("--cap", type=float, default=0.0,
                     help="the most one build may spend: Kiro credits with --provider kiro, else US dollars")
    _model_args(hub, minutes=False)

    ex = sub.add_parser("export", help="copy the raised app to a folder that can be committed and run anywhere")
    ex.add_argument("run_dir")
    ex.add_argument("out")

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

    au = sub.add_parser("automate", help="run the plan's AI jobs: they read the app and queue proposals")
    au.add_argument("run_dir")
    au.add_argument("--only", default=None, metavar="CAP-ID", help="run one capability's job")
    au.add_argument("--ttl-hours", type=float, default=24.0, help="how long a proposal waits before it expires")
    au.add_argument("--every", type=float, default=None, metavar="MIN", help="repeat every MIN minutes")
    au.add_argument("--times", type=int, default=None, help="with --every, stop after this many passes")
    _model_args(au)

    rv = sub.add_parser("review", help="list proposals, or approve or reject one (no model)")
    rv.add_argument("run_dir")
    rv.add_argument("--all", action="store_true", help="list every proposal, not only those waiting")
    what = rv.add_mutually_exclusive_group()
    what.add_argument("--approve", metavar="ID")
    what.add_argument("--reject", metavar="ID")
    rv.add_argument("--note", default="", help="why, for a rejection (later AI runs read it)")
    rv.add_argument("--by", default="", help="who decides")

    parser.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"],
                        help="JSON log lines go to stderr; stdout stays clean for MCP")
    args = parser.parse_args(argv)
    handlers = {"drain": _drain, "judge": _judge, "answer": _answer, "mcp": _mcp, "raise": _raise,
                "links": _links, "gateway": _gateway, "relink": _relink, "ask": _ask, "heartbeat": _heartbeat,
                "automate": _automate, "review": _review, "web": _web, "export": _export, "hub": _hub}
    from . import obs
    obs.setup_logging(args.log_level)
    run_dir = getattr(args, "run_dir", None)
    if run_dir is not None and args.command in ("links", "gateway", "relink", "ask", "heartbeat", "automate", "review", "web",
                                                "export"):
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
    if args.base_run and not (Path(args.base_run) / "run.json").is_file():
        print(f"{args.base_run} is not a run folder", file=sys.stderr)
        return 2
    model = _model(args) if args.assess else None
    budget = Budget(max_turns=args.assess_turns,
                    max_seconds=args.assess_minutes * 60 if args.assess_minutes else _seconds(args))
    try:
        out = run_drain(args.jar, args.out, args.cache, args.workers, scanner=args.osv_scanner,
                        model=model, budget=budget, history=args.history, base_run=args.base_run,
                        second_look=not args.no_second_look, claim_check=args.check_claims,
                        only=args.only, folders=tuple(args.folder))
    except JarError as e:
        print(e, file=sys.stderr)
        return 2
    from . import obs
    obs.trace_to(out, "drain")
    run = json.loads((out / "run.json").read_text(encoding="utf-8"))
    print(f"run written to {out}")
    for o in run["organs"]:
        print(f"  {o['id']:<16} {o['status']:<12} rules {o.get('rules', 0):<4} {o['commit'] or '-'}")
        d = json.loads((out / o["id"] / "dossier.json").read_text(encoding="utf-8"))
        if missed := sum(c["missed"] for c in d.get("coverage", [])):
            print(f"    WARNING: {missed} code folders have no or almost no findings")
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
            print(f"  note: {p['last_error']}")
        if p.get("warning"):
            print(f"  WARNING: {p['warning']}")
        if p.get("not_approved_by_policy"):
            print(f"  not approved by policy: {'; '.join(p['not_approved_by_policy'])}")
        if p.get("lost_rules"):
            print(f"  the new app will not keep {p['lost_rules']} of the old rules; plan.md lists every one")
        if p.get("unresolved_objections"):
            print(f"  unresolved objections: {', '.join(p['unresolved_objections'])}")
        print("  waiting for a person: kodoku answer <run> --by NAME --approve | --reject | --revise NOTE | --edits FILE")


def _judge(args) -> int:
    from .agent import Budget
    from .judge import JudgeError, run_judge
    try:
        s = run_judge(args.run_dir, _model(args), args.baseline, restart=args.restart,
                      budget=Budget(max_turns=args.turns, max_seconds=_seconds(args)),
                      auto_approve=args.auto_approve, rounds=args.rounds)
    except JudgeError as e:
        print(e, file=sys.stderr)
        return 2
    _print_summary(s)
    return 0 if not s["failure"] else 1


def _answer(args) -> int:
    from .agent import Budget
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
        s = answer_judge(args.run_dir, answer, model, budget=Budget(max_turns=args.turns, max_seconds=_seconds(args)))
    except JudgeError as e:
        print(e, file=sys.stderr)
        return 2
    _print_summary(s)
    return 0 if not s["failure"] else 1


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
        res = run_raise(args.run_dir, _model(args), Budget(max_turns=args.turns, max_seconds=_seconds(args)),
                        only=args.only, workers=args.workers, mutant_limit=args.mutants, threshold=args.threshold,
                        restart=args.restart)
    except RaiseError as e:
        print(e, file=sys.stderr)
        return 2
    for r in res:
        score = "-" if r["mutation_score"] is None else f"{r['mutation_score']:.2f}"
        print(f"  {r['target']:<20} {'raised' if r['passed'] else 'burned':<8} mutation {score:<5} {r['reason']}")
    from .links import check_links
    links_ok = _print_links(check_links(args.run_dir))
    return 0 if all(r["passed"] for r in res) and links_ok else 1


def _print_links(rep: dict) -> bool:
    for r in rep["links"]:
        state = "joined" if r["ok"] else "broken"
        print(f"  {r['link']:<40} {r['from']} -> {r['to']} {state}: {r['accepted']} of {r['samples']} records taken"
              + (f"; {'; '.join(r['problems'][:3])}" if r["problems"] else ""))
    return rep["ok"]


def _links(args) -> int:
    run_dir = _resolve_run(args.run_dir)
    from .judge import JudgeError
    from .links import check_links
    try:
        rep = check_links(run_dir, samples=args.samples)
    except (FileNotFoundError, JudgeError) as e:
        print(e, file=sys.stderr)
        return 2
    if not rep["links"]:
        print("the plan has no links")
    return 0 if _print_links(rep) else 1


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
    if args.ai:
        gw.extractor = _model(args)
    server = serve_gateway(gw)

    async def run() -> None:
        async with stdio_server() as (r, w):
            await server.run(r, w, server.create_initialization_options())

    anyio.run(run)
    return 0


def _relink(args) -> int:
    run_dir = _resolve_run(args.run_dir)
    from .bridges import BridgeError, approve, propose, relink_path
    from .judge import JudgeError
    try:
        if args.approve:
            body = approve(run_dir, args.by)
            print(f"approved {len(body['bridges'])} bridge(s) by {body['approval']['by']}; "
                  f"next: kodoku links {args.run_dir}")
            return 0
        from .agent import Budget
        out = propose(_model(args), run_dir, budget=Budget(max_turns=12, max_seconds=_seconds(args)))
    except (FileNotFoundError, JudgeError, BridgeError, ValueError) as e:
        print(e, file=sys.stderr)
        return 2
    for b in out["bridges"]:
        print(f"  {b['id']:<28} {b['from']} -> {b['to']}: {b['plain']}")
    for n in out["notes"]:
        print(f"  note: {n}")
    print(f"  if one part fails, links still standing: {out['survival']}")
    print(f"{len(out['bridges'])} bridge(s) passed every check ({out['outcome']}); waiting for a person in "
          f"{relink_path(run_dir)}: kodoku relink {args.run_dir} --approve --by \"Your Name\"")
    return 0 if out["bridges"] else 1


def _web(args) -> int:
    from .web import serve
    try:
        serve(_resolve_run(args.run_dir), args.host, args.port, args.public_host, _model(args) if args.ask else None)
    except (FileNotFoundError, ValueError, OSError) as e:
        print(e, file=sys.stderr)
        return 2
    return 0


def _hub(args) -> int:
    from .hub import serve_hub
    flags = [f for k in ("provider", "model", "effort") if getattr(args, k) for f in (f"--{k}", getattr(args, k))]
    try:
        serve_hub(args.apps, args.host, args.port, args.public_host, args.builds, flags, args.cap)
    except (FileNotFoundError, ValueError, OSError) as e:
        print(e, file=sys.stderr)
        return 2
    return 0


def _export(args) -> int:
    from .judge import JudgeError
    from .web import export_app
    try:
        files = export_app(_resolve_run(args.run_dir), args.out)
    except (FileNotFoundError, ValueError, JudgeError, OSError) as e:
        print(e, file=sys.stderr)
        return 2
    print(f"{len(files)} files in {args.out}; try it with: kodoku web {args.out}")
    return 0


def _ask(args) -> int:
    run_dir = _resolve_run(args.run_dir)
    from .fuse import open_app
    from .agent import Budget
    from . import obs
    from .live import ask, save_answer, terminal_confirm
    try:
        gw = open_app(run_dir, who="kodoku-ask")
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        return 2
    if not gw.organs:
        print("no raised organ passed its lock check; nothing to ask", file=sys.stderr)
        return 2
    res = ask(gw, _model(args), args.question, terminal_confirm,
              budget=Budget(max_turns=30, max_seconds=_seconds(args, 10)))
    save_answer(run_dir, args.question, res)
    if res.answer is None:
        print(f"no answer: {res.outcome}: {res.detail}", file=sys.stderr)
        return 1
    print(obs.plain(res.answer))
    print()
    print(f"(used: {', '.join(res.used_tools) or 'nothing'})")
    return 0


def _automate(args) -> int:
    import time
    from datetime import timedelta

    from .agent import Budget

    from . import obs
    from .automate import run_automate
    from .judge import JudgeError
    run_dir = _resolve_run(args.run_dir)
    model, passes = _model(args), 0
    while True:
        try:
            results = run_automate(run_dir, model, args.only, timedelta(hours=args.ttl_hours),
                                   budget=Budget(max_turns=30, max_seconds=_seconds(args, 10)))
        except (JudgeError, FileNotFoundError, ValueError) as e:
            print(e, file=sys.stderr)
            return 2
        for r in results:
            print(f"{r.capability:40} {r.outcome:10} reads {r.reads:3}  proposed {', '.join(r.proposed) or 'nothing'}")
            print(f"  {obs.plain(r.summary[:300])}")
        if not results:
            print("no AI capability of the approved plan has its parts served")
        passes += 1
        if args.every is None or (args.times is not None and passes >= args.times):
            break
        time.sleep(max(1.0, args.every * 60))
    print(f"waiting for a person: kodoku review {run_dir}")
    return 0 if all(r.outcome == "finished" for r in results) else 1


def _review(args) -> int:
    from .automate import approve, open_queue, reject, render
    run_dir = _resolve_run(args.run_dir)
    q = open_queue(run_dir)
    try:
        if args.reject:
            r = reject(q, args.reject, args.by, args.note)
        elif args.approve:
            from .fuse import open_app
            try:
                gw = open_app(run_dir, who=f"review {args.by}".strip())
            except FileNotFoundError as e:
                print(e, file=sys.stderr)
                return 2
            try:
                r = approve(gw, q, args.approve, args.by)
            finally:
                gw.close()
        else:
            rows = q.all() if args.all else q.all("pending")
            for p in rows:
                print(render(p))
                print()
            print(f"{len(rows)} {'proposals' if args.all else 'waiting for a person'}")
            return 0
        print(f"{r['status']}: {r['detail']}")
        return 0 if r["status"] in ("done", "rejected") else 1
    finally:
        q.close()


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
    lk = rep["links"]
    print(f"  links: {lk['detail']}" if lk["outcome"] != "checked" else
          f"  links: {sum(r['ok'] for r in lk['links'])} of {len(lk['links'])} joined")
    for r in lk["links"]:
        if not r["ok"]:
            print(f"    {r['link']} broken: {'; '.join(r['problems'][:3])}")
    chain = rep["audit"]
    print(f"  audit log: {chain['lines']} lines, " + ("chain intact" if chain["ok"] else
          f"BROKEN at line {chain['first_bad_line']}: {chain['reason']}"))
    if args.write_ci:
        try:
            files = write_ci(args.write_ci, str(run_dir).replace("\\", "/"))
        except ValueError as e:
            print(e, file=sys.stderr)
            return 2
        for f in files:
            print(f"wrote {f}")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
