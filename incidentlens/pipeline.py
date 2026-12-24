"""parse -> group -> detect -> correlate -> analyze -> notify"""

from __future__ import annotations

import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from .analyzer import analyze_incident
from .config import Settings
from .correlate import attach_deploys, correlate, find_deploys
from .detector import DetectorConfig, detect_incidents
from .grouping import group_errors
from .llm import LLMClient, build_client
from .models import SEVERITY_RANK, ErrorGroup, Incident, LogRecord
from .notifier import build_slack_payload, send_slack
from .text import redact, truncate

log = logging.getLogger(__name__)


@dataclass
class PipelineResult:
    report: dict
    groups: list[ErrorGroup]
    alerts: list[Incident]  # root incidents (one per alert)
    incidents: list[Incident]  # every detected incident, before merging


def _iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _related_dict(r: Incident, shared: int) -> dict:
    return {
        "id": r.id, "service": r.service, "template": r.group.template, "total": r.total,
        "start": _iso(r.start), "shared_traces": shared,
    }


def incident_to_dict(inc: Incident) -> dict:
    g = inc.group
    return {
        "id": inc.id,
        "service": inc.service,
        "level": g.level,
        "kind": inc.kind,
        "template": g.template,
        "exception": g.exception,
        "top_frame": g.top_frame,
        "start": _iso(inc.start),
        "end": _iso(inc.end),
        "total": inc.total,
        "peak": inc.peak,
        "baseline_per_window": inc.baseline_per_window,
        "timeline": [{"t": ts.strftime("%H:%M"), "count": c} for ts, c in inc.timeline],
        "samples": [truncate(redact(s), 400) for s in g.samples[:3]],
        "stack": redact("\n".join(g.stack_sample.splitlines()[:25])),
        "locations": [f"{r.source}:{r.line}" for r in inc.records[:10]],
        "related": [_related_dict(r, inc.shared_traces.get(r.id, 0)) for r in inc.related],
        "deploys": [{"ts": _iso(d.ts), "service": d.service, "message": d.message} for d in inc.deploys],
        "rca": inc.rca.model_dump() if inc.rca else None,
    }


def run_pipeline(records: list[LogRecord], settings: Optional[Settings] = None,
                 client: Optional[LLMClient] = None, use_llm: bool = True,
                 notify: bool = False, sources: Optional[list[str]] = None) -> PipelineResult:
    settings = settings or Settings()
    records = sorted(records, key=lambda r: r.ts)
    if client is None and use_llm:
        client = build_client(settings)

    groups = group_errors(records)
    cfg = DetectorConfig(settings.window_minutes, settings.baseline_windows,
                         settings.min_count, settings.spike_factor)
    incidents = detect_incidents(groups, cfg)
    alerts = correlate(incidents)
    attach_deploys(alerts, find_deploys(records), timedelta(minutes=settings.deploy_lookback_minutes))

    workers = 4 if client is not None else 1
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for inc, rca in zip(alerts, pool.map(lambda i: analyze_incident(i, client), alerts)):
            inc.rca = rca
    alerts.sort(key=lambda i: (SEVERITY_RANK[i.rca.severity], i.start))

    incident_dicts = [incident_to_dict(i) for i in alerts]
    notified = 0
    if notify:
        for d in incident_dicts:
            payload = build_slack_payload(d, settings.dashboard_url)
            if settings.slack_webhook_url:
                try:
                    send_slack(payload, settings.slack_webhook_url)
                    notified += 1
                except Exception as exc:
                    log.warning("Slack notification failed for %s: %s", d["id"], exc)
            else:
                log.info("Dry run (no SLACK_WEBHOOK_URL): %s", payload["text"])

    errors = sum(g.count for g in groups)
    report = {
        "run_id": uuid.uuid4().hex[:12],
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "analyzer": client.name if client is not None else "offline-rules",
        "sources": sources or sorted({r.source for r in records}),
        "stats": {
            "records": len(records),
            "error_records": errors,
            "groups": len(groups),
            "incidents": len(incidents),
            "alerts": len(alerts),
            "merged_by_correlation": len(incidents) - len(alerts),
            "slack_sent": notified,
            "time_range": [_iso(records[0].ts), _iso(records[-1].ts)] if records else None,
        },
        "incidents": incident_dicts,
        "groups": [
            {"id": g.id, "service": g.service, "level": g.level, "template": g.template,
             "exception": g.exception, "count": g.count,
             "first_seen": _iso(g.first_seen), "last_seen": _iso(g.last_seen)}
            for g in groups[:50]
        ],
    }
    return PipelineResult(report=report, groups=groups, alerts=alerts, incidents=incidents)
