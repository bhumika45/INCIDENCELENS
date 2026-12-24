"""Parse application logs into LogRecords.

Supports, in the same file or across files:
  * JSON lines (common in containers / microservices)
  * plain-text lines like `2026-12-21 10:00:01,123 ERROR [svc] [trace=abc] message`
  * multi-line Java stack traces and Python tracebacks, which are attached to
    the record they follow
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from .models import LogRecord

LOG_SUFFIXES = {".log", ".jsonl", ".json", ".txt"}

HEADER_RE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d{1,6})?(?:Z|[+-]\d{2}:?\d{2})?)\s+"
    r"(?P<level>TRACE|DEBUG|INFO|NOTICE|WARN|WARNING|ERROR|ERR|SEVERE|FATAL|CRITICAL)\b\s*"
    r"(?:\[(?P<service>[^\]]+)\]\s*)?"
    r"(?:\[(?:trace|trace_id|traceId)=(?P<trace>[^\]]+)\]\s*)?"
    r"(?P<msg>.*)$",
    re.IGNORECASE,
)

TS_KEYS = ("timestamp", "ts", "time", "@timestamp", "datetime")
LEVEL_KEYS = ("level", "severity", "lvl", "log.level", "levelname")
SERVICE_KEYS = ("service", "service.name", "app", "application")
MSG_KEYS = ("message", "msg", "log", "text")
STACK_KEYS = ("stack", "stack_trace", "stacktrace", "exception", "exc_info", "error.stack")
TRACE_KEYS = ("trace_id", "traceId", "trace", "trace.id")

_LEVELS = {"WARNING": "WARN", "ERR": "ERROR", "SEVERE": "ERROR", "CRITICAL": "FATAL", "NOTICE": "INFO"}


def normalize_level(level: str) -> str:
    level = (level or "INFO").strip().upper()
    return _LEVELS.get(level, level)


def parse_ts(value: Any) -> Optional[datetime]:
    if isinstance(value, (int, float)):
        secs = value / 1000 if value > 1e12 else value
        return datetime.fromtimestamp(secs, tz=timezone.utc)
    if not isinstance(value, str):
        return None
    s = value.strip().replace(",", ".")
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _flatten(obj: dict, prefix: str = "") -> dict:
    flat: dict = {}
    for k, v in obj.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            flat.update(_flatten(v, key + "."))
        else:
            flat[key] = v
    return flat


def _first(d: dict, keys: Iterable[str]) -> Any:
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


def _from_json(obj: dict, source: str, line: int, default_service: str) -> Optional[LogRecord]:
    d = _flatten(obj)
    ts = parse_ts(_first(d, TS_KEYS))
    msg = _first(d, MSG_KEYS)
    if ts is None or msg is None:
        return None
    stack = _first(d, STACK_KEYS) or ""
    if isinstance(stack, list):
        stack = "\n".join(map(str, stack))
    trace = _first(d, TRACE_KEYS)
    return LogRecord(
        ts=ts,
        level=normalize_level(str(_first(d, LEVEL_KEYS) or "INFO")),
        service=str(_first(d, SERVICE_KEYS) or default_service),
        message=str(msg),
        stack=str(stack),
        trace_id=str(trace) if trace else None,
        source=source,
        line=line,
    )


def parse_lines(lines: Iterable[str], source: str = "input.log",
                default_service: Optional[str] = None) -> list[LogRecord]:
    default_service = default_service or Path(source).stem or "unknown"
    records: list[LogRecord] = []
    current: Optional[LogRecord] = None
    for i, raw in enumerate(lines, start=1):
        line = raw.rstrip("\r\n")
        if not line.strip():
            continue
        if line.lstrip().startswith("{"):
            try:
                obj = json.loads(line)
            except ValueError:
                obj = None
            if isinstance(obj, dict):
                rec = _from_json(obj, source, i, default_service)
                if rec is not None:
                    records.append(rec)
                    current = rec
                    continue
        m = HEADER_RE.match(line)
        if m:
            ts = parse_ts(m.group("ts"))
            if ts is not None:
                rec = LogRecord(
                    ts=ts,
                    level=normalize_level(m.group("level")),
                    service=(m.group("service") or default_service).strip(),
                    message=m.group("msg").strip(),
                    trace_id=(m.group("trace") or None),
                    source=source,
                    line=i,
                )
                records.append(rec)
                current = rec
                continue
        # Continuation line (stack trace, traceback, wrapped message)
        if current is not None:
            current.stack = f"{current.stack}\n{line}" if current.stack else line
    return records


def parse_text(text: str, source: str = "input.log",
               default_service: Optional[str] = None) -> list[LogRecord]:
    return parse_lines(text.splitlines(), source=source, default_service=default_service)


def log_files(path: str | Path) -> list[Path]:
    p = Path(path)
    if p.is_file():
        return [p]
    return sorted(f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in LOG_SUFFIXES
                  and f.name != "ground_truth.json")


def parse_path(path: str | Path) -> list[LogRecord]:
    records: list[LogRecord] = []
    for f in log_files(path):
        with f.open(encoding="utf-8", errors="replace") as fh:
            records.extend(parse_lines(fh, source=f.name, default_service=f.stem))
    records.sort(key=lambda r: r.ts)
    return records
