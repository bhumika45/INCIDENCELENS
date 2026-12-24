"""Slack alerts via an incoming webhook (Block Kit message)."""

from __future__ import annotations

import httpx

SEVERITY_ICON = {
    "critical": ":red_circle:",
    "high": ":large_orange_circle:",
    "medium": ":large_yellow_circle:",
    "low": ":white_circle:",
}


def _esc(text: str) -> str:
    """Slack mrkdwn needs &, < and > escaped."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_slack_payload(incident: dict, dashboard_url: str = "") -> dict:
    rca = incident["rca"]
    sev = rca["severity"]
    icon = SEVERITY_ICON.get(sev, ":white_circle:")
    fixes = "\n".join(f"• {_esc(f)}" for f in rca["suggested_fixes"][:4]) or "• n/a"
    related = ", ".join(sorted({r["service"] for r in incident["related"]})) or "none"
    blocks = [
        {"type": "header", "text": {"type": "plain_text", "text": rca["title"][:150]}},
        {"type": "section", "fields": [
            {"type": "mrkdwn", "text": f"*Severity*\n{icon} {sev.upper()}"},
            {"type": "mrkdwn", "text": f"*Service*\n{_esc(incident['service'])}"},
            {"type": "mrkdwn", "text": f"*Errors*\n{incident['total']} ({incident['kind'].replace('_', ' ')})"},
            {"type": "mrkdwn", "text": f"*Started*\n{incident['start']}"},
            {"type": "mrkdwn", "text": f"*Category*\n{rca['category'].replace('_', ' ')}"},
            {"type": "mrkdwn", "text": f"*Confidence*\n{round(rca['confidence'] * 100)}%"},
        ]},
        {"type": "section", "text": {"type": "mrkdwn",
                                     "text": f"*Likely root cause*\n{_esc(rca['root_cause'])}"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*Suggested fixes*\n{fixes}"}},
        {"type": "context", "elements": [
            {"type": "mrkdwn",
             "text": f"Also affected: {_esc(related)} · analyzed by {_esc(rca['analyzed_by'])}"},
        ]},
    ]
    if dashboard_url:
        blocks.append({"type": "actions", "elements": [{
            "type": "button", "text": {"type": "plain_text", "text": "Open in IncidentLens"},
            "url": f"{dashboard_url.rstrip('/')}/#{incident['id']}",
        }]})
    return {"text": _esc(f"[{sev.upper()}] {rca['title']}"), "blocks": blocks}


def send_slack(payload: dict, webhook_url: str, timeout: float = 10.0) -> bool:
    resp = httpx.post(webhook_url, json=payload, timeout=timeout)
    resp.raise_for_status()
    return True
