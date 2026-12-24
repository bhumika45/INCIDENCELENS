"""Command line interface.

  python -m incidentlens generate --out sample_logs      # simulated logs + ground truth
  python -m incidentlens analyze sample_logs [--notify] [--json report.json]
  python -m incidentlens demo                            # generate + analyze in one step
  python -m incidentlens serve                           # API + dashboard on :8000
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import tempfile
import textwrap

from .config import Settings
from .parser import parse_path
from .pipeline import run_pipeline
from .simulator import write_logs

SEV_TAG = {"critical": "CRITICAL", "high": "HIGH", "medium": "MEDIUM", "low": "LOW"}


def print_report(report: dict) -> None:
    s = report["stats"]
    print(f"\nIncidentLens · analyzer: {report['analyzer']}")
    print(f"{s['records']:,} log records · {s['error_records']:,} errors · {s['groups']} error groups "
          f"· {s['incidents']} incidents · {s['alerts']} alerts "
          f"({s['merged_by_correlation']} merged by trace correlation)\n")
    if not report["incidents"]:
        print("No incidents detected.")
    for inc in report["incidents"]:
        rca = inc["rca"]
        print(f"[{SEV_TAG[rca['severity']]}] {rca['title']}")
        print(f"  {inc['service']} · {inc['kind'].replace('_', ' ')} · {inc['total']} errors · "
              f"started {inc['start']} · {rca['category'].replace('_', ' ')} "
              f"({round(rca['confidence'] * 100)}% confidence)")
        for line in textwrap.wrap(f"Root cause: {rca['root_cause']}", 100):
            print(f"  {line}")
        if rca["suggested_fixes"]:
            print(f"  Fix: {rca['suggested_fixes'][0]}")
        for r in inc["related"]:
            print(f"  Also affected: {r['service']} ({r['total']} errors, {r['shared_traces']} shared requests)")
        print()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="incidentlens", description="AI log analyzer for production incidents")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="write simulated logs with injected incidents")
    g.add_argument("--out", default="sample_logs")
    g.add_argument("--seed", type=int, default=7)

    a = sub.add_parser("analyze", help="analyze a log file or a folder of logs")
    a.add_argument("path")
    a.add_argument("--notify", action="store_true", help="send alerts to Slack")
    a.add_argument("--offline", action="store_true", help="skip the LLM, use the rule-based analyzer")
    a.add_argument("--json", metavar="FILE", help="also write the full report as JSON")

    d = sub.add_parser("demo", help="generate simulated logs and analyze them")
    d.add_argument("--seed", type=int, default=7)
    d.add_argument("--offline", action="store_true")

    s = sub.add_parser("serve", help="run the API and dashboard")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)

    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    settings = Settings.from_env()

    if args.cmd == "generate":
        truth = write_logs(args.out, seed=args.seed)
        print(f"Wrote {truth['total_lines']:,} log lines to {args.out}/ "
              f"({len(truth['incidents'])} injected incidents, see ground_truth.json)")
        return 0

    if args.cmd == "serve":
        import uvicorn
        uvicorn.run("incidentlens.api:app", host=args.host, port=args.port)
        return 0

    if args.cmd == "demo":
        with tempfile.TemporaryDirectory() as tmp:
            write_logs(tmp, seed=args.seed)
            records = parse_path(tmp)
        report = run_pipeline(records, settings, use_llm=not args.offline).report
        print_report(report)
        return 0

    records = parse_path(args.path)
    if not records:
        print(f"No log records found in {args.path}", file=sys.stderr)
        return 1
    report = run_pipeline(records, settings, use_llm=not args.offline, notify=args.notify).report
    print_report(report)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
        print(f"Report written to {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
