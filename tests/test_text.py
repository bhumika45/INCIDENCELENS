from incidentlens.text import exception_and_frame, mask, redact


def test_mask_variables():
    m = mask("Order ORD-10293 failed after 5000ms for user a.b@x.com from 10.0.0.12:8080 "
             "id=3f2b1c4e-1111-2222-3333-444455556666 url=https://api.pay.example/v1/charge?id=9")
    assert "ORD-<NUM>" in m and "<NUM>ms" in m and "<EMAIL>" in m and "<IP>" in m
    assert "<UUID>" in m and "<URL:api.pay.example>" in m
    assert "10293" not in m


def test_mask_keeps_versions_and_words():
    assert mask("Deployed version v2.4.0 of HikariPool") == "Deployed version v2.4.0 of HikariPool"


def test_redact_secrets_and_pii():
    r = redact("login a@b.com password=hunter2 Authorization: Bearer abcdefghijk12345 "
               "card 4111 1111 1111 1111 phone +91 9876543210 api_key=sk-123456")
    for secret in ("a@b.com", "hunter2", "abcdefghijk12345", "4111 1111", "9876543210", "sk-123456"):
        assert secret not in r
    assert "<EMAIL>" in r and "<REDACTED>" in r


def test_java_exception_and_app_frame():
    stack = ("java.lang.NullPointerException: x\n"
             "\tat org.springframework.Foo.bar(Foo.java:1)\n"
             "\tat com.shop.inventory.StockService.reserve(StockService.java:142)\n")
    exc, frame = exception_and_frame("Failed", stack)
    assert exc == "java.lang.NullPointerException"
    assert frame == "com.shop.inventory.StockService.reserve"


def test_python_exception_and_innermost_app_frame():
    stack = ('Traceback (most recent call last):\n'
             '  File "/app/notify/sms.py", line 48, in send_sms\n'
             '    x()\n'
             '  File "/usr/lib/python3.12/site-packages/requests/api.py", line 9, in post\n'
             '    y()\n'
             'requests.exceptions.ReadTimeout: timed out')
    exc, frame = exception_and_frame("Failed", stack)
    assert exc == "requests.exceptions.ReadTimeout"
    assert frame == "sms.py:send_sms"
