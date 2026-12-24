from incidentlens.parser import parse_text

JAVA = """2026-12-21 09:02:11,123 ERROR [inventory-service] [trace=abc123] Failed to reserve stock for SKU-1234
java.lang.NullPointerException: Cannot invoke "Warehouse.getId()" because "warehouse" is null
\tat com.shop.inventory.service.StockService.reserve(StockService.java:142)
\tat org.springframework.web.servlet.FrameworkServlet.service(FrameworkServlet.java:883)
2026-12-21 09:02:12,500 INFO  [inventory-service] Reserved 2 units of SKU-77
"""

PY = """2026-12-21 09:58:01.250 ERROR [notification-service] Failed to send SMS for order ORD-1
Traceback (most recent call last):
  File "/app/notify/sms.py", line 48, in send_sms
    resp = self.session.post(url)
requests.exceptions.ReadTimeout: Read timed out. (read timeout=10)
"""


def test_json_lines():
    text = ('{"timestamp":"2026-12-21T08:00:01.000Z","level":"error","service":"payment-service",'
            '"message":"boom","trace_id":"t1","stack":"x.y.BoomException: boom"}\n'
            '{"ts": 1797840000000, "severity": "WARNING", "msg": "slow"}\n')
    recs = parse_text(text, source="payment.log")
    assert len(recs) == 2
    assert recs[0].level == "ERROR" and recs[0].service == "payment-service"
    assert recs[0].trace_id == "t1" and recs[0].line == 1
    assert recs[1].level == "WARN" and recs[1].service == "payment"  # falls back to file name
    assert recs[1].ts.tzinfo is not None


def test_java_stack_trace_is_attached():
    recs = parse_text(JAVA, source="inventory-service.log")
    assert [r.level for r in recs] == ["ERROR", "INFO"]
    assert recs[0].trace_id == "abc123"
    assert "NullPointerException" in recs[0].stack
    assert recs[0].stack.count("\n") == 2
    assert recs[1].line == 5


def test_python_traceback_is_attached():
    recs = parse_text(PY, source="notification-service.log")
    assert len(recs) == 1
    assert recs[0].stack.startswith("Traceback")
    assert recs[0].stack.endswith("(read timeout=10)")


def test_garbage_lines_before_first_record_are_ignored():
    recs = parse_text("random banner\n\n" + JAVA)
    assert len(recs) == 2
