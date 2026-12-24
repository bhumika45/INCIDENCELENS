"""Score IncidentLens against simulated logs with known (injected) incidents.

    python scripts/evaluate.py                       # offline rule-based analyzer
    python scripts/evaluate.py --analyzer llm        # uses LLM_* settings from .env
    python scripts/evaluate.py --seeds 1 2 3 4 5 --out eval/results.md

Metrics
  Grouping   purity: share of error lines whose group's majority label matches theirs
             fragmentation: groups per true error type (1.0 is ideal)
  Detection  recall: injected incidents that raised an alert
             precision: alerts that belong to an injected incident (no false alarms,
             no duplicate alert for a symptom)
             correlation: symptoms merged into their cause's alert
  RCA        category accuracy, and "trigger identified": the root cause names the
             real trigger (e.g. the bad deploy version, Redis, the disk)
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from incidentlens.config import Settings  # noqa: E402
from incidentlens.parser import parse_path  # noqa: E402
from incidentlens.pipeline import run_pipeline  # noqa: E402
from incidentlens.simulator import write_logs  # noqa: E402


def label_of(rec, labels):
    return labels.get(f"{rec.source}:{rec.line}", "unlabeled")


def majority(records, labels):
    return Counter(label_of(r, labels) for r in records).most_common(1)[0][0]


def score_run(seed: int, use_llm: bool, settings: Settings) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        truth = write_logs(tmp, seed=seed)
        records = parse_path(tmp)
    t0 = time.perf_counter()
    result = run_pipeline(records, settings, use_llm=use_llm)
    elapsed = time.perf_counter() - t0
    labels = truth["labels"]
    injected = {i["id"]: i for i in truth["incidents"]}
    symptoms = {i["symptom"]: i["id"] for i in truth["incidents"] if i["symptom"]}

    # grouping
    correct = total = 0
    groups_per_label: dict[str, set] = defaultdict(set)
    for g in result.groups:
        c = Counter(label_of(r, labels) for r in g.records)
        correct += c.most_common(1)[0][1]
        total += g.count
        for lab in c:
            groups_per_label[lab].add(g.id)
    fragmentation = sum(len(v) for v in groups_per_label.values()) / max(1, len(groups_per_label))

    # detection + RCA
    detected, true_alerts, false_alerts, merged = set(), 0, [], 0
    cat_ok = trig_ok = 0
    per_incident = {}
    for alert in result.alerts:
        lab = majority(alert.records, labels)
        if lab not in injected:
            false_alerts.append(lab)
            continue
        true_alerts += 1
        detected.add(lab)
        inc = injected[lab]
        related = {majority(r.records, labels) for r in alert.related}
        if inc["symptom"] and inc["symptom"] in related:
            merged += 1
        rca = alert.rca
        text = f"{rca.summary} {rca.root_cause}".lower()
        c_ok = rca.category in inc["categories"]
        t_ok = any(k.lower() in text for k in inc["keywords"])
        cat_ok += c_ok
        trig_ok += t_ok
        per_incident[lab] = {"category": rca.category, "category_ok": c_ok, "trigger_ok": t_ok,
                             "analyzed_by": rca.analyzed_by}

    n_alerts = len(result.alerts)
    return {
        "seed": seed,
        "lines": truth["total_lines"],
        "error_lines": total,
        "purity": correct / max(1, total),
        "fragmentation": fragmentation,
        "recall": len(detected) / len(injected),
        "precision": true_alerts / max(1, n_alerts),
        "false_alerts": false_alerts,
        "correlation": merged / max(1, len(symptoms)),
        "incidents_before_merge": len(result.incidents),
        "alerts": n_alerts,
        "category_acc": cat_ok / max(1, len(detected)),
        "trigger_acc": trig_ok / max(1, len(detected)),
        "per_incident": per_incident,
        "analyzer": result.report["analyzer"],
        "seconds": elapsed,
    }


def pct(x: float) -> str:
    return f"{x * 100:.0f}%"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--analyzer", choices=["offline", "llm"], default="offline")
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    ap.add_argument("--out", help="write a markdown summary to this file")
    args = ap.parse_args()

    settings = Settings.from_env()
    use_llm = args.analyzer == "llm"
    if use_llm and not settings.llm_enabled:
        print("Set LLM_PROVIDER=openai, LLM_MODEL and LLM_API_KEY (see .env.example) first.")
        return 1

    runs = [score_run(s, use_llm, settings) for s in args.seeds]
    avg = lambda k: sum(r[k] for r in runs) / len(runs)  # noqa: E731
    analyzer = runs[0]["analyzer"]

    rows = [
        ("Log lines per run (avg)", f"{avg('lines'):,.0f}"),
        ("Error lines per run (avg)", f"{avg('error_lines'):,.0f}"),
        ("Grouping purity", pct(avg("purity"))),
        ("Groups per true error type (1.0 = ideal)", f"{avg('fragmentation'):.2f}"),
        ("Incident recall", pct(avg("recall"))),
        ("Alert precision", pct(avg("precision"))),
        ("Symptoms merged into their cause", pct(avg("correlation"))),
        ("Incidents before correlation -> alerts (avg)",
         f"{avg('incidents_before_merge'):.1f} -> {avg('alerts'):.1f}"),
        ("Root-cause category accuracy", pct(avg("category_acc"))),
        ("Root cause names the real trigger", pct(avg("trigger_acc"))),
        ("Pipeline time per run (avg)", f"{avg('seconds'):.2f}s"),
    ]

    per_inc: dict[str, list] = defaultdict(list)
    for r in runs:
        for k, v in r["per_incident"].items():
            per_inc[k].append(v)

    lines = [f"## Evaluation: {analyzer}", "",
             f"{len(runs)} simulated runs (seeds {', '.join(map(str, args.seeds))}), "
             "6 injected incidents each.", "",
             "| Metric | Result |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in rows]
    lines += ["", "| Incident | Category correct | Trigger named |", "|---|---|---|"]
    for k in sorted(per_inc):
        v = per_inc[k]
        lines.append(f"| {k} | {sum(x['category_ok'] for x in v)}/{len(v)} | "
                     f"{sum(x['trigger_ok'] for x in v)}/{len(v)} |")
    fa = [lab for r in runs for lab in r["false_alerts"]]
    if fa:
        lines += ["", f"False or duplicate alerts: {Counter(fa)}"]
    text = "\n".join(lines)
    print(text)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(f"\nSaved to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
