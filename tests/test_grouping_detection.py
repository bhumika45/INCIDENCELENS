from incidentlens.correlate import attach_deploys, correlate, find_deploys
from incidentlens.detector import DetectorConfig, detect_incidents
from incidentlens.grouping import group_errors


def test_messages_with_different_ids_share_a_group(make_rec):
    recs = [make_rec(0, f"Payment failed for order ORD-{i}: timeout after {i * 10}ms") for i in range(20)]
    recs.append(make_rec(1, "Disk full on /var/log"))
    groups = group_errors(recs)
    assert len(groups) == 2
    assert groups[0].count == 20
    assert groups[0].template == "Payment failed for order ORD-<NUM>: timeout after <NUM>ms"


def test_drain_merges_unmasked_variable_tokens(make_rec):
    recs = [make_rec(0, f"Session expired for user_{n} on node alpha") for n in ("ab", "cd", "ef")]
    groups = group_errors(recs)
    assert len(groups) == 1
    assert groups[0].template == "Session expired for <*> on node alpha"


def test_different_exceptions_are_not_merged(make_rec):
    a = make_rec(0, "Request failed", stack="java.lang.NullPointerException: x\n\tat com.a.B.c(B.java:1)")
    b = make_rec(0, "Request failed", stack="java.lang.IllegalStateException: x\n\tat com.a.B.c(B.java:1)")
    assert len(group_errors([a, b])) == 2


def test_info_lines_are_not_grouped(make_rec):
    assert group_errors([make_rec(0, "all good", level="INFO")]) == []


def test_steady_background_errors_do_not_alert(make_rec):
    # one error every 5 minutes for 3 hours
    recs = [make_rec(m, "Validation failed: quantity must be > 0") for m in range(0, 180, 5)]
    assert detect_incidents(group_errors(recs)) == []


def test_new_error_burst_is_detected(make_rec):
    recs = [make_rec(60 + i * 0.2, "Connection refused to redis:6379") for i in range(40)]
    incidents = detect_incidents(group_errors(recs))
    assert len(incidents) == 1
    assert incidents[0].kind == "new_error" and incidents[0].total == 40


def test_spike_over_existing_baseline(make_rec):
    base = [make_rec(m, "Upstream timeout calling search") for m in range(0, 120, 3)]  # ~1.7 per window
    burst = [make_rec(120 + i * 0.1, "Upstream timeout calling search") for i in range(30)]
    incidents = detect_incidents(group_errors(base + burst), DetectorConfig())
    assert len(incidents) == 1
    assert incidents[0].kind == "spike" and incidents[0].total >= 30


def test_correlation_picks_the_upstream_cause(make_rec):
    recs = []
    for i in range(20):
        t = 30 + i * 0.25
        recs.append(make_rec(t, "DB pool exhausted", service="payment", trace=f"t{i}"))
        recs.append(make_rec(t + 0.01, "payment returned 502", service="order", trace=f"t{i}"))
    roots = correlate(detect_incidents(group_errors(recs)))
    assert len(roots) == 1
    assert roots[0].service == "payment"
    assert [r.service for r in roots[0].related] == ["order"]
    assert list(roots[0].shared_traces.values()) == [20]


def test_unrelated_incidents_stay_separate(make_rec):
    a = [make_rec(30 + i * 0.2, "A failed", service="a", trace=f"a{i}") for i in range(20)]
    b = [make_rec(30 + i * 0.2, "B failed", service="b", trace=f"b{i}") for i in range(20)]
    assert len(correlate(detect_incidents(group_errors(a + b)))) == 2


def test_recent_deploy_is_attached(make_rec):
    errs = [make_rec(60 + i * 0.2, "NPE in reserve", service="inventory") for i in range(20)]
    deploy = make_rec(58, "Deployed inventory version 2.4.0 by ci", service="inventory", level="INFO")
    old = make_rec(5, "Deployed inventory version 2.3.9 by ci", service="inventory", level="INFO")
    roots = correlate(detect_incidents(group_errors(errs)))
    attach_deploys(roots, find_deploys([deploy, old, *errs]))
    assert [d.message for d in roots[0].deploys] == ["Deployed inventory version 2.4.0 by ci"]
