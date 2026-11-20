"""Command line: ``kodoku drain jar/crisis.yaml``."""

from __future__ import annotations

import argparse
import json
import sys

from .jar import JarError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kodoku")
    sub = parser.add_subparsers(dest="command", required=True)
    drain = sub.add_parser("drain", help="fetch, license-check, index and scan every organ in a jar")
    drain.add_argument("jar")
    drain.add_argument("--out", default="runs")
    drain.add_argument("--cache", default=".kodoku-cache")
    drain.add_argument("--workers", type=int, default=4)
    drain.add_argument("--osv-scanner", default=None)
    args = parser.parse_args(argv)

    from .drain import run_drain

    try:
        out = run_drain(args.jar, args.out, args.cache, args.workers, scanner=args.osv_scanner)
    except JarError as e:
        print(e, file=sys.stderr)
        return 2
    run = json.loads((out / "run.json").read_text(encoding="utf-8"))
    print(f"run written to {out}")
    for o in run["organs"]:
        print(f"  {o['id']:<16} {o['status']:<12} {o['commit'] or '-'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
