import json

from incidentlens.analyzer import analyze_incident, offline_analysis
from incidentlens.detector import detect_incidents
from incidentlens.grouping import group_errors
from incidentlens.notifier import build_slack_payload
from incidentlens.pipeline import incident_to_dict

GOOD = {
    "title": "Redis down", "summary": "Logins fail.", "root_cause": "Redis refused connections.",
    "category": "Cache", "confidence": 0.9, "severity": "HIGH",
    "evidence": ["65 errors"], "suggested_fixes": ["Restart Redis"], "next_steps": ["Check memory"],
}


class FakeLLM:
    name = "llm:fake"

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def complete(self, system, user):
        self.calls.append(user)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def _incident(make_rec, msg="Error connecting to redis-sessions:6379. Connection refused."):
    recs = [make_rec(60 + i * 0.2, msg, service="auth-service", trace=f"t{i}") for i in range(30)]
    return detect_incidents(group_errors(recs))[0]


def test_offline_rules_classify_known_patterns(make_rec):
    rca = offline_analysis(_incident(make_rec))
    assert rca.category == "cache"
    assert rca.analyzed_by == "offline-rules"


def test_offline_unknown_pattern(make_rec):
    rca = offline_analysis(_incident(make_rec, "Something strange happened in module Z"))
    assert rca.category == "unknown" and rca.confidence < 0.5


def test_llm_output_is_validated_and_normalized(make_rec):
    rca = analyze_incident(_incident(make_rec), FakeLLM([json.dumps(GOOD)]))
    assert rca.category == "cache" and rca.severity == "high"
    assert rca.analyzed_by == "llm:fake"


def test_code_fenced_json_is_accepted(make_rec):
    rca = analyze_incident(_incident(make_rec), FakeLLM([f"Sure!\n```json\n{json.dumps(GOOD)}\n```"]))
    assert rca.title == "Redis down"


def test_invalid_json_is_retried_with_the_error(make_rec):
    llm = FakeLLM(["not json at all", json.dumps(GOOD)])
    rca = analyze_incident(_incident(make_rec), llm)
    assert rca.analyzed_by == "llm:fake"
    assert len(llm.calls) == 2 and "previous reply was not valid" in llm.calls[1]


def test_llm_failure_falls_back_to_offline(make_rec):
    rca = analyze_incident(_incident(make_rec), FakeLLM([RuntimeError("rate limited")]))
    assert rca.analyzed_by.startswith("offline-rules")


def test_prompt_is_redacted(make_rec):
    llm = FakeLLM([json.dumps(GOOD)])
    analyze_incident(_incident(make_rec, "Login failed for priya@example.com password=hunter2"), llm)
    assert "priya@example.com" not in llm.calls[0] and "hunter2" not in llm.calls[0]


def test_slack_payload_escapes_markup(make_rec):
    inc = _incident(make_rec)
    inc.rca = offline_analysis(inc)
    inc.rca.root_cause = "Pool <exhausted> & retries"
    payload = build_slack_payload(incident_to_dict(inc), dashboard_url="http://localhost:8000")
    assert payload["blocks"][0]["type"] == "header"
    cause = payload["blocks"][2]["text"]["text"]
    assert "&lt;exhausted&gt; &amp; retries" in cause  # mrkdwn needs <, > and & escaped
    assert payload["blocks"][-1]["elements"][0]["url"].endswith(inc.id)


def test_offline_title_uses_a_real_message(make_rec):
    rca = offline_analysis(_incident(make_rec))
    assert rca.title == "auth-service: Error connecting to redis-sessions:6379. Connection refused."
