"""Run the whole pipeline on simulated logs and check it against the ground truth."""

import json
from collections import Counter

import pytest
from fastapi.testclient import TestClient

from incidentlens.config import Settings
from incidentlens.parser import parse_path
from incidentlens.pipeline import run_pipeline
from incidentlens.simulator import write_logs


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    out = tmp_path_factory.mktemp("logs")
    truth = write_logs(out, seed=7)
    result = run_pipeline(parse_path(out), Settings(), use_llm=False)
    return truth, result


def majority(inc, labels):
    c = Counter(labels[f"{r.source}:{r.line}"] for r in inc.records)
    return c.most_common(1)[0][0]


def test_every_injected_incident_raises_exactly_one_alert(run):
    truth, result = run
    labels = truth["labels"]
    alert_labels = [majority(a, labels) for a in result.alerts]
    assert sorted(alert_labels) == sorted(i["id"] for i in truth["incidents"])


def test_symptoms_are_merged_into_their_cause(run):
    truth, result = run
    labels = truth["labels"]
    for alert in result.alerts:
        root = majority(alert, labels)
        related = {majority(r, labels) for r in alert.related}
        expected = next(i["symptom"] for i in truth["incidents"] if i["id"] == root)
        assert related == ({expected} if expected else set())


def test_groups_are_pure(run):
    truth, result = run
    labels = truth["labels"]
    for g in result.groups:
        c = Counter(labels[f"{r.source}:{r.line}"] for r in g.records)
        assert len(c) == 1, (g.template, c)


def test_report_is_json_serializable(run):
    _, result = run
    json.dumps(result.report)
    assert result.report["stats"]["alerts"] == 6


def test_api_demo_and_lookup(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("LLM_PROVIDER", "offline")
    monkeypatch.delenv("SLACK_WEBHOOK_URL", raising=False)
    import importlib

    import incidentlens.api as api
    importlib.reload(api)
    client = TestClient(api.app)
    assert client.get("/api/health").json()["analyzer"] == "offline-rules"
    assert client.get("/").status_code == 200
    report = client.post("/api/demo").json()
    assert report["stats"]["alerts"] == 6
    inc_id = report["incidents"][0]["id"]
    assert client.get(f"/api/incidents/{inc_id}").json()["id"] == inc_id
    dry = client.post(f"/api/incidents/{inc_id}/notify").json()
    assert dry["dry_run"] is True and dry["payload"]["blocks"]
    assert client.get("/api/report/latest").json()["run_id"] == report["run_id"]


def test_api_analyze_upload(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test2.db"))
    monkeypatch.setenv("LLM_PROVIDER", "offline")
    import importlib

    import incidentlens.api as api
    importlib.reload(api)
    client = TestClient(api.app)
    lines = [f'{{"timestamp":"2026-12-21T08:{m:02d}:00Z","level":"ERROR","service":"auth",'
             f'"message":"Error connecting to redis:6379. Connection refused."}}' for m in range(10, 20)]
    r = client.post("/api/analyze", json={"logs": [{"name": "auth.log", "content": "\n".join(lines)}]})
    assert r.status_code == 200
    assert r.json()["incidents"][0]["rca"]["category"] == "cache"
    assert client.post("/api/analyze", json={"logs": [{"name": "x.log", "content": "nothing"}]}).status_code == 422
