"""SQLite storage for analysis reports."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from typing import Optional


class ReportStore:
    def __init__(self, path: str = "incidentlens.db"):
        self.path = path
        with closing(self._conn()) as c, c:
            c.execute("CREATE TABLE IF NOT EXISTS reports ("
                      "run_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, body TEXT NOT NULL)")

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def save(self, report: dict) -> None:
        with closing(self._conn()) as c, c:
            c.execute("INSERT OR REPLACE INTO reports VALUES (?, ?, ?)",
                      (report["run_id"], report["created_at"], json.dumps(report)))

    def latest(self) -> Optional[dict]:
        with closing(self._conn()) as c:
            row = c.execute("SELECT body FROM reports ORDER BY created_at DESC LIMIT 1").fetchone()
        return json.loads(row[0]) if row else None

    def find_incident(self, incident_id: str) -> Optional[dict]:
        with closing(self._conn()) as c:
            rows = c.execute("SELECT body FROM reports ORDER BY created_at DESC LIMIT 20").fetchall()
        for (body,) in rows:
            for inc in json.loads(body)["incidents"]:
                if inc["id"] == incident_id:
                    return inc
        return None
