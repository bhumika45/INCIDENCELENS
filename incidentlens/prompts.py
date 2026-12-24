"""Prompt construction. Everything sent to the LLM is redacted first."""

from __future__ import annotations

from datetime import datetime

from .models import CATEGORIES, Incident
from .text import redact, truncate

SYSTEM_PROMPT = f"""You are a senior Site Reliability Engineer doing incident triage.
You receive evidence extracted from production logs: an error group that spiked,
sample messages, a stack trace, an error timeline, errors in other services that
share the same requests (trace ids), and recent deploys.

Rules:
- Base every statement on the evidence. Do not invent services, metrics or events.
- When several services fail together, the error that happens first in the shared
  requests is usually the cause and the others are symptoms.
- A new error that starts shortly after a deploy of the same service is most
  likely caused by that deploy; say which version.
- A deploy that does not match the failing component is not evidence by itself.
- If the evidence is weak, lower the confidence and say what to check.

Reply with ONE JSON object and nothing else, using exactly these keys:
{{
  "title": "short incident title, at most 12 words",
  "summary": "2-3 sentences an on-call engineer can read in 10 seconds",
  "root_cause": "the most likely underlying cause, citing the evidence",
  "category": one of {list(CATEGORIES)},
  "confidence": a number from 0 to 1,
  "severity": one of ["critical", "high", "medium", "low"],
  "evidence": ["specific facts from the logs that support the root cause"],
  "suggested_fixes": ["concrete actions, most urgent first"],
  "next_steps": ["what to check to confirm the root cause"]
}}"""


def _t(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%d %H:%M:%S UTC")


def build_user_prompt(inc: Incident, max_stack_lines: int = 30) -> str:
    g = inc.group
    parts = [
        "## Incident",
        f"Type: {'new error never seen before' if inc.kind == 'new_error' else 'spike of an existing error'}",
        f"Service: {g.service}",
        f"Level: {g.level}",
        f"Exception: {g.exception or 'n/a'}",
        f"Top application frame: {g.top_frame or 'n/a'}",
        f"Message template: {redact(g.template)}",
        f"Errors in this episode: {inc.total} between {_t(inc.start)} and {_t(inc.end)}",
        f"Peak per window: {inc.peak} (baseline before: {inc.baseline_per_window} per window)",
        "",
        "## Sample messages",
    ]
    for s in g.samples[:3]:
        parts.append(f"- {truncate(redact(s), 300)}")
    if g.stack_sample:
        stack = "\n".join(g.stack_sample.splitlines()[:max_stack_lines])
        parts += ["", "## Stack trace (first lines)", truncate(redact(stack), 3000)]
    parts += ["", "## Error count per window"]
    parts.append(", ".join(f"{ts:%H:%M}={c}" for ts, c in inc.timeline))

    parts += ["", "## Errors in other services sharing the same requests"]
    if inc.related:
        for r in inc.related:
            shared = inc.shared_traces.get(r.id, 0)
            lag = (r.start - inc.start).total_seconds()
            parts.append(
                f"- {r.service}: \"{truncate(redact(r.group.template), 200)}\" x{r.total}, "
                f"started {lag:+.0f}s relative to this incident, {shared} shared trace ids")
    else:
        parts.append("- none")

    parts += ["", "## Deploys of affected services in the 30 minutes before"]
    if inc.deploys:
        for d in inc.deploys:
            mins = (inc.start - d.ts).total_seconds() / 60
            parts.append(f"- {_t(d.ts)} ({mins:.0f} min before): {redact(d.message)}")
    else:
        parts.append("- none")
    return "\n".join(parts)
