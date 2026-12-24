"""Core data structures."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

Category = Literal[
    "database",
    "cache",
    "external_dependency",
    "resource_exhaustion",
    "code_bug",
    "configuration",
    "network",
    "unknown",
]
Severity = Literal["critical", "high", "medium", "low"]

CATEGORIES: tuple[str, ...] = Category.__args__  # type: ignore[attr-defined]
SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}


@dataclass
class LogRecord:
    ts: datetime
    level: str
    service: str
    message: str
    stack: str = ""
    trace_id: Optional[str] = None
    source: str = ""  # file the record came from
    line: int = 0  # 1-based line where the record starts


@dataclass
class ErrorGroup:
    """A cluster of error records that share one message template."""

    id: str
    service: str
    level: str
    template: str
    exception: Optional[str] = None
    top_frame: Optional[str] = None
    records: list[LogRecord] = field(default_factory=list)
    samples: list[str] = field(default_factory=list)
    stack_sample: str = ""

    def add(self, rec: LogRecord, max_samples: int = 5) -> None:
        self.records.append(rec)
        if len(self.samples) < max_samples and rec.message not in self.samples:
            self.samples.append(rec.message)
        if not self.stack_sample and rec.stack:
            self.stack_sample = rec.stack

    @property
    def count(self) -> int:
        return len(self.records)

    @property
    def first_seen(self) -> datetime:
        return min(r.ts for r in self.records)

    @property
    def last_seen(self) -> datetime:
        return max(r.ts for r in self.records)


class RootCauseAnalysis(BaseModel):
    """Structured output we require from the LLM (validated with pydantic)."""

    title: str
    summary: str
    root_cause: str
    category: Category = "unknown"
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    severity: Severity = "medium"
    evidence: list[str] = Field(default_factory=list)
    suggested_fixes: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    analyzed_by: str = "unknown"

    @field_validator("title")
    @classmethod
    def _short_title(cls, v: str) -> str:
        v = " ".join(v.split())
        return v if len(v) <= 120 else v[:117] + "..."

    @field_validator("category", mode="before")
    @classmethod
    def _norm_category(cls, v: object) -> object:
        if isinstance(v, str):
            v = v.strip().lower().replace(" ", "_").replace("-", "_")
            return v if v in CATEGORIES else "unknown"
        return v

    @field_validator("severity", mode="before")
    @classmethod
    def _norm_severity(cls, v: object) -> object:
        if isinstance(v, str):
            v = v.strip().lower()
            return v if v in SEVERITY_RANK else "medium"
        return v


@dataclass
class Incident:
    """An abnormal episode of one error group (a new error or a spike)."""

    id: str
    group: ErrorGroup
    kind: str  # "new_error" | "spike"
    start: datetime
    end: datetime
    total: int
    peak: int
    baseline_per_window: float
    timeline: list[tuple[datetime, int]]
    records: list[LogRecord]
    related: list["Incident"] = field(default_factory=list)
    shared_traces: dict[str, int] = field(default_factory=dict)
    deploys: list[LogRecord] = field(default_factory=list)
    rca: Optional[RootCauseAnalysis] = None

    @property
    def service(self) -> str:
        return self.group.service

    @property
    def trace_ids(self) -> set[str]:
        return {r.trace_id for r in self.records if r.trace_id}
