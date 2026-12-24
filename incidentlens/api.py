"""FastAPI service: upload logs, run the analysis, browse incidents, send alerts.

Run with:  uvicorn incidentlens.api:app --reload
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import __version__
from .config import Settings
from .notifier import build_slack_payload, send_slack
from .parser import parse_path, parse_text
from .pipeline import run_pipeline
from .simulator import write_logs
from .store import ReportStore

MAX_UPLOAD_CHARS = 25_000_000
STATIC = Path(__file__).parent / "static"

settings = Settings.from_env()
store = ReportStore(settings.db_path)
app = FastAPI(title="IncidentLens", version=__version__,
              description="AI log analyzer for production incidents")


class LogFile(BaseModel):
    name: str = Field(default="upload.log", max_length=200)
    content: str


class AnalyzeRequest(BaseModel):
    logs: list[LogFile] = Field(min_length=1, max_length=50)
    notify: bool = False


def _analyzer_name() -> str:
    return f"llm:{settings.llm_model}" if settings.llm_enabled else "offline-rules"


@app.get("/", include_in_schema=False)
def dashboard() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "version": __version__, "analyzer": _analyzer_name(),
            "slack": bool(settings.slack_webhook_url)}


@app.post("/api/analyze")
def analyze(req: AnalyzeRequest) -> dict:
    if sum(len(f.content) for f in req.logs) > MAX_UPLOAD_CHARS:
        raise HTTPException(413, "Logs too large (limit 25 MB per request)")
    records = []
    for f in req.logs:
        name = Path(f.name).name or "upload.log"
        records.extend(parse_text(f.content, source=name, default_service=Path(name).stem))
    if not records:
        raise HTTPException(422, "No log records could be parsed from the upload")
    report = run_pipeline(records, settings, notify=req.notify).report
    store.save(report)
    return report


@app.post("/api/demo")
def demo(seed: int = 7) -> dict:
    """Generate simulated microservice logs with injected incidents and analyze them."""
    with tempfile.TemporaryDirectory() as tmp:
        write_logs(tmp, seed=seed)
        records = parse_path(tmp)
        report = run_pipeline(records, settings).report
    store.save(report)
    return report


@app.get("/api/report/latest")
def latest() -> dict:
    report = store.latest()
    if report is None:
        raise HTTPException(404, "No analysis yet")
    return report


@app.get("/api/incidents/{incident_id}")
def incident(incident_id: str) -> dict:
    inc = store.find_incident(incident_id)
    if inc is None:
        raise HTTPException(404, "Incident not found")
    return inc


@app.post("/api/incidents/{incident_id}/notify")
def notify(incident_id: str) -> dict:
    inc = store.find_incident(incident_id)
    if inc is None:
        raise HTTPException(404, "Incident not found")
    payload = build_slack_payload(inc, settings.dashboard_url)
    if not settings.slack_webhook_url:
        return {"sent": False, "dry_run": True, "payload": payload}
    try:
        send_slack(payload, settings.slack_webhook_url)
    except Exception as exc:
        raise HTTPException(502, f"Slack rejected the alert: {exc}") from exc
    return {"sent": True, "dry_run": False}
