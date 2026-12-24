"""Root-cause analysis: LLM with validated JSON output, plus an offline baseline.

The offline analyzer is a small rule set. It keeps the tool usable without an
API key, acts as the fallback when the LLM fails, and is the baseline the LLM
is compared against in `scripts/evaluate.py`.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Optional

from pydantic import ValidationError

from .detector import heuristic_severity
from .llm import LLMClient
from .models import Incident, RootCauseAnalysis
from .prompts import SYSTEM_PROMPT, build_user_prompt
from .text import redact, truncate

log = logging.getLogger(__name__)

# (pattern, category, root cause, fixes). First match wins, so order matters.
RULES: list[tuple[re.Pattern, str, str, list[str]]] = [
    (re.compile(r"(connection|db|database|jdbc|hikari)\s*pool[^\n]*(exhaust|limit)|"
                r"connection is not available|too many connections", re.I),
     "resource_exhaustion",
     "Connection pool exhausted: requests wait for a free connection and time out.",
     ["Check for slow queries or leaked connections holding the pool.",
      "Temporarily raise the pool size or scale the service.",
      "Add a timeout and circuit breaker around the dependency."]),
    (re.compile(r"\b(redis|memcache[d]?)\b.*(refused|timeout|timed out|unavailable|error)", re.I),
     "cache",
     "The cache server is unreachable, so requests that depend on it fail.",
     ["Check the cache server's health, memory and restarts.",
      "Verify network access and the host/port configuration.",
      "Degrade gracefully when the cache is down."]),
    (re.compile(r"out ?of ?memory|OutOfMemoryError|no space left|disk (is )?full|too many open files", re.I),
     "resource_exhaustion",
     "A host resource (memory, disk or file handles) is exhausted.",
     ["Free or add the exhausted resource (disk, memory, file handles).",
      "Add log rotation or retention limits.",
      "Alert on resource usage before it reaches 100%."]),
    (re.compile(r"\b(sql|jdbc|postgres|mysql|database|deadlock|constraint)\b", re.I),
     "database",
     "Database operations are failing.",
     ["Check database health, locks and recent schema changes.",
      "Inspect slow-query logs for the failing statements."]),
    (re.compile(r"missing (required )?(config|env|environment variable|property)|"
                r"invalid configuration|config(uration)? error", re.I),
     "configuration",
     "The service is missing or has invalid configuration.",
     ["Compare the running configuration with the expected values.",
      "Roll back the last configuration change."]),
    (re.compile(r"time[d]? ?out|502|503|504|bad gateway|service unavailable", re.I),
     "external_dependency",
     "A downstream dependency is slow or unavailable, so calls time out or fail.",
     ["Check the dependency's status page or health endpoint.",
      "Add retries with backoff and a circuit breaker.",
      "Queue work for later instead of failing the request."]),
    (re.compile(r"connection (refused|reset)|unknown host|name resolution|ECONNREFUSED|ECONNRESET", re.I),
     "network",
     "Network connections to a dependency are being refused or reset.",
     ["Check that the dependency is running and reachable.",
      "Verify DNS, security groups and firewall rules."]),
    (re.compile(r"NullPointerException|TypeError|KeyError|IndexError|AttributeError|NameError|"
                r"ClassCastException|IllegalStateException|IllegalArgumentException|"
                r"IndexOutOfBounds|ArithmeticException", re.I),
     "code_bug",
     "An application bug (unexpected null, type or index error) is failing requests.",
     ["Reproduce with the failing input and fix the code path in the top frame.",
      "Add a test for this case."]),
]


def offline_analysis(inc: Incident, note: str = "") -> RootCauseAnalysis:
    g = inc.group
    text = " ".join(filter(None, [g.exception or "", g.template, g.stack_sample[:2000]]))
    category, root_cause, fixes = "unknown", "No known pattern matched this error.", [
        "Read the stack trace and recent changes to the service."]
    confidence = 0.25
    for pattern, cat, cause, fx in RULES:
        if pattern.search(text):
            category, root_cause, fixes, confidence = cat, cause, list(fx), 0.55
            break

    evidence = [f"{inc.total} x \"{truncate(g.template, 160)}\" in {g.service}"]
    if g.exception:
        evidence.append(f"Exception: {g.exception}" + (f" at {g.top_frame}" if g.top_frame else ""))
    for r in inc.related:
        evidence.append(f"{r.total} related errors in {r.service} on the same requests")

    if inc.deploys and category in ("code_bug", "unknown", "configuration"):
        d = inc.deploys[0]
        mins = (inc.start - d.ts).total_seconds() / 60
        root_cause += f" The errors began {mins:.0f} min after: \"{d.message}\"; that deploy is the likely trigger."
        fixes.insert(0, f"Roll back the deploy of {d.service} if the errors continue.")
        evidence.append(f"Deploy {mins:.0f} min before: {d.message}")
        confidence = min(0.75, confidence + 0.2)

    if inc.related:
        root_cause += f" Errors in {', '.join(sorted({r.service for r in inc.related}))} are symptoms of this."

    if g.exception:
        what = g.exception.split(".")[-1]
        if g.top_frame:
            what += f" in {'.'.join(g.top_frame.split('.')[-2:])}"
    else:
        what = redact(g.samples[0]) if g.samples else g.template
    title = f"{g.service}: {truncate(what, 80)}"
    return RootCauseAnalysis(
        title=title,
        summary=f"{inc.total} errors in {g.service} "
                f"({'new error' if inc.kind == 'new_error' else 'spike'}) starting {inc.start:%H:%M} UTC.",
        root_cause=root_cause,
        category=category,
        confidence=confidence,
        severity=heuristic_severity(inc),
        evidence=evidence,
        suggested_fixes=fixes,
        next_steps=["Confirm the cause in the service's metrics and recent changes."],
        analyzed_by="offline-rules" + (f" ({note})" if note else ""),
    )


def _extract_json(raw: str) -> dict:
    raw = raw.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", raw, re.S)
    if fence:
        raw = fence.group(1).strip()
    if not raw.startswith("{"):
        start, end = raw.find("{"), raw.rfind("}")
        if start != -1 and end > start:
            raw = raw[start: end + 1]
    return json.loads(raw)


def analyze_incident(inc: Incident, client: Optional[LLMClient] = None,
                     max_attempts: int = 2) -> RootCauseAnalysis:
    if client is None:
        return offline_analysis(inc)

    user = build_user_prompt(inc)
    for attempt in range(1, max_attempts + 1):
        try:
            raw = client.complete(SYSTEM_PROMPT, user)
        except Exception as exc:  # network error, rate limit, bad key...
            log.warning("LLM call failed for %s: %s", inc.id, exc)
            return offline_analysis(inc, note="LLM unavailable")
        try:
            data = _extract_json(raw)
            data["analyzed_by"] = client.name
            return RootCauseAnalysis.model_validate(data)
        except (ValueError, ValidationError) as exc:
            log.warning("Invalid LLM output for %s (attempt %d): %s", inc.id, attempt, exc)
            user += ("\n\nYour previous reply was not valid. Error: "
                     f"{truncate(str(exc), 400)}\nReply with the JSON object only.")
    return offline_analysis(inc, note="LLM output invalid")
