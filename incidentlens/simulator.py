"""Simulated e-commerce microservice logs with injected incidents.

Writes one log file per service (JSON lines for most services, plain text with
Java stack traces / Python tracebacks for two of them) plus `ground_truth.json`,
which labels every ERROR/FATAL record with the incident that produced it. The
ground truth is what `scripts/evaluate.py` scores the pipeline against.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

START = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
DURATION_MIN = 180
TEXT_SERVICES = {"inventory-service", "notification-service"}

# Injected incidents. `categories` lists every category we accept as correct,
# `keywords` are words a correct root cause should mention (the "trigger").
INCIDENTS: list[dict] = [
    {
        "id": "I1",
        "service": "payment-service",
        "start_min": 25,
        "end_min": 37,
        "title": "Payment DB connection pool exhausted",
        "categories": ["resource_exhaustion", "database"],
        "keywords": ["pool"],
        "symptom": "I1-symptom",
    },
    {
        "id": "I2",
        "service": "inventory-service",
        "start_min": 62,
        "end_min": 80,
        "title": "NullPointerException introduced by inventory-service v2.4.0",
        "categories": ["code_bug"],
        "keywords": ["2.4.0", "deploy"],
        "symptom": "I2-symptom",
    },
    {
        "id": "I3",
        "service": "auth-service",
        "start_min": 95,
        "end_min": 103,
        "title": "Redis session store down",
        "categories": ["cache", "network"],
        "keywords": ["redis"],
        "symptom": None,
    },
    {
        "id": "I4",
        "service": "notification-service",
        "start_min": 118,
        "end_min": 130,
        "title": "SMS provider timeouts",
        "categories": ["external_dependency", "network"],
        "keywords": ["provider", "smsgate", "sms gateway"],
        "symptom": None,
    },
    {
        "id": "I5",
        "service": "order-service",
        "start_min": 140,
        "end_min": 152,
        "title": "Kafka consumer kicked out of group (max.poll.interval.ms exceeded)",
        "categories": ["configuration", "resource_exhaustion"],
        "keywords": ["max.poll.interval", "rebalanc", "kicked out", "processing time",
                     "takes too long", "too slow", "longer than"],
        "symptom": None,
    },
    {
        "id": "I6",
        "service": "api-gateway",
        "start_min": 165,
        "end_min": 172,
        "title": "Gateway disk full",
        "categories": ["resource_exhaustion"],
        "keywords": ["disk", "space"],
        "symptom": None,
    },
]

PAYMENT_POOL_STACK = """java.sql.SQLTransientConnectionException: HikariPool-1 - Connection is not available, request timed out after 30000ms.
\tat com.zaxxer.hikari.pool.HikariPool.createTimeoutException(HikariPool.java:696)
\tat com.zaxxer.hikari.pool.HikariPool.getConnection(HikariPool.java:181)
\tat com.zaxxer.hikari.HikariDataSource.getConnection(HikariDataSource.java:100)
\tat com.shop.payment.repo.PaymentRepository.save(PaymentRepository.java:88)
\tat com.shop.payment.service.PaymentService.authorize(PaymentService.java:64)
\tat com.shop.payment.api.PaymentController.authorize(PaymentController.java:41)"""

INVENTORY_NPE_STACK = """java.lang.NullPointerException: Cannot invoke "com.shop.inventory.model.Warehouse.getId()" because "warehouse" is null
\tat com.shop.inventory.service.StockService.reserve(StockService.java:142)
\tat com.shop.inventory.api.StockController.reserve(StockController.java:57)
\tat org.springframework.web.servlet.FrameworkServlet.service(FrameworkServlet.java:883)
\tat javax.servlet.http.HttpServlet.service(HttpServlet.java:764)"""

REDIS_STACK = """Traceback (most recent call last):
  File "/app/auth/sessions.py", line 31, in get_session
    raw = self.redis.get(f"session:{session_id}")
  File "/usr/local/lib/python3.12/site-packages/redis/client.py", line 1260, in get
    return self.execute_command("GET", name)
redis.exceptions.ConnectionError: Error 111 connecting to redis-sessions:6379. Connection refused."""

SMS_STACK = """Traceback (most recent call last):
  File "/app/notify/sms.py", line 48, in send_sms
    resp = self.session.post(self.url, json=payload, timeout=10)
  File "/usr/local/lib/python3.12/site-packages/requests/sessions.py", line 637, in post
    return self.request("POST", url, data=data, json=json, **kwargs)
requests.exceptions.ReadTimeout: HTTPSConnectionPool(host='api.smsgate.example', port=443): Read timed out. (read timeout=10)"""

KAFKA_STACK = """org.apache.kafka.clients.consumer.CommitFailedException: Offset commit cannot be completed since the consumer is not part of an active group for auto partition assignment; it is likely that the consumer was kicked out of the group. This means that the time between subsequent calls to poll() was longer than the configured max.poll.interval.ms, which typically implies that the poll loop is spending too much time processing messages.
\tat org.apache.kafka.clients.consumer.internals.ConsumerCoordinator.sendOffsetCommitRequest(ConsumerCoordinator.java:1256)
\tat org.apache.kafka.clients.consumer.KafkaConsumer.commitSync(KafkaConsumer.java:1458)
\tat com.shop.order.events.OrderEventsConsumer.poll(OrderEventsConsumer.java:73)"""


@dataclass
class Event:
    ts: datetime
    service: str
    level: str
    msg: str
    stack: str = ""
    trace: Optional[str] = None
    label: Optional[str] = None  # set on ERROR/FATAL events


class Simulator:
    def __init__(self, seed: int = 7, start: datetime = START, duration_min: int = DURATION_MIN):
        self.rng = random.Random(seed)
        self.start = start
        self.end = start + timedelta(minutes=duration_min)
        self.events: list[Event] = []
        self._order = 10000

    # helpers
    def _trace(self) -> str:
        return f"{self.rng.getrandbits(64):016x}"

    def _active(self, inc_id: str, t: datetime) -> bool:
        inc = next(i for i in INCIDENTS if i["id"] == inc_id)
        m = (t - self.start).total_seconds() / 60
        return inc["start_min"] <= m < inc["end_min"]

    def _emit(self, t: datetime, service: str, level: str, msg: str, stack: str = "",
              trace: Optional[str] = None, label: Optional[str] = None) -> None:
        if level in ("ERROR", "FATAL") and label is None:
            label = "noise"
        self.events.append(Event(t, service, level, msg, stack, trace, label))

    def _after(self, t: datetime, ms: float) -> datetime:
        return t + timedelta(milliseconds=ms)

    def _gateway(self, t: datetime, tr: str, request: str, status: int) -> None:
        ms = int(self.rng.lognormvariate(3.5, 0.5))
        if self._active("I6", t):
            self._emit(t, "api-gateway", "ERROR",
                       "Failed to write access log /var/log/gateway/access.log: "
                       "[Errno 28] No space left on device", trace=tr, label="I6")
        elif status == 404:
            self._emit(t, "api-gateway", "WARN", f"404 Not Found {request}", trace=tr)
        else:
            self._emit(t, "api-gateway", "INFO", f"{request} {status} {ms}ms", trace=tr)

    # traffic
    def browse(self, t: datetime) -> None:
        tr = self._trace()
        pid = self.rng.randint(1, 5000)
        status = 404 if self.rng.random() < 0.03 else 200
        self._gateway(t, tr, f"GET /api/products/{pid}", status)

    def login(self, t: datetime) -> None:
        tr = self._trace()
        self._gateway(t, tr, "POST /api/auth/login", 200)
        t2 = self._after(t, self.rng.uniform(5, 40))
        uid = self.rng.randint(1, 90000)
        if self._active("I3", t):
            self._emit(t2, "auth-service", "ERROR",
                       "Session lookup failed: Error 111 connecting to redis-sessions:6379. "
                       "Connection refused.", stack=REDIS_STACK, trace=tr, label="I3")
        elif self.rng.random() < 0.08:
            self._emit(t2, "auth-service", "WARN",
                       f"Invalid credentials for user user{uid}@example.com", trace=tr)
        else:
            self._emit(t2, "auth-service", "INFO", f"User u{uid} logged in", trace=tr)

    def order(self, t: datetime) -> None:
        tr = self._trace()
        self._order += 1
        oid = f"ORD-{self._order}"
        qty = self.rng.randint(1, 4)
        sku = self.rng.randint(1000, 9999)
        self._gateway(t, tr, "POST /api/orders", 201)
        t = self._after(t, self.rng.uniform(5, 30))
        self._emit(t, "order-service", "INFO", f"Creating order {oid} for {qty} item(s)", trace=tr)

        t = self._after(t, self.rng.uniform(20, 120))
        if self._active("I2", t) and self.rng.random() < 0.45:
            self._emit(t, "inventory-service", "ERROR", f"Failed to reserve stock for SKU-{sku}",
                       stack=INVENTORY_NPE_STACK, trace=tr, label="I2")
            self._emit(self._after(t, 300), "order-service", "ERROR",
                       f"Stock reservation failed for order {oid}: inventory-service returned HTTP 500",
                       trace=tr, label="I2-symptom")
            return
        self._emit(t, "inventory-service", "INFO", f"Reserved {qty} units of SKU-{sku}", trace=tr)

        t = self._after(t, self.rng.uniform(100, 400))
        if self._active("I1", t) and self.rng.random() < 0.6:
            self._emit(t, "payment-service", "ERROR",
                       f"Failed to authorize payment for order {oid}: HikariPool-1 - Connection is "
                       "not available, request timed out after 30000ms.",
                       stack=PAYMENT_POOL_STACK, trace=tr, label="I1")
            self._emit(self._after(t, 300), "order-service", "ERROR",
                       f"Payment call failed for order {oid}: payment-service returned 502 Bad Gateway",
                       trace=tr, label="I1-symptom")
            return
        if self.rng.random() < 0.02:
            self._emit(t, "payment-service", "ERROR",
                       f"Card declined by issuer for order {oid}: insufficient funds", trace=tr,
                       label="noise:card-declined")
            return
        amount = self.rng.randint(199, 9999)
        self._emit(t, "payment-service", "INFO",
                   f"Payment authorized for order {oid}: amount={amount} INR", trace=tr)

        t = self._after(t, self.rng.uniform(10, 50))
        self._emit(t, "order-service", "INFO", f"Order {oid} confirmed", trace=tr)

        t = self._after(t, self.rng.uniform(50, 300))
        if self._active("I4", t):
            self._emit(t, "notification-service", "ERROR", f"Failed to send SMS for order {oid}",
                       stack=SMS_STACK, trace=tr, label="I4")
        else:
            self._emit(t, "notification-service", "INFO",
                       f"Sent order confirmation SMS for {oid}", trace=tr)

    def background(self) -> None:
        # Steady, expected business errors: must NOT trigger alerts.
        t = self.start
        while True:
            t += timedelta(minutes=self.rng.expovariate(0.12))
            if t >= self.end:
                break
            self._emit(t, "order-service", "ERROR",
                       "Validation failed for order request: quantity must be greater than 0",
                       trace=self._trace(), label="noise:validation")
        # Deploys: one that causes I2, two harmless ones (distractors).
        self._emit(self.start + timedelta(minutes=5), "payment-service", "INFO",
                   "Deployed payment-service version 3.1.2 (commit a81e0c4) by ci-bot")
        i2 = next(i for i in INCIDENTS if i["id"] == "I2")
        self._emit(self.start + timedelta(minutes=i2["start_min"] - 2), "inventory-service", "INFO",
                   "Deployed inventory-service version 2.4.0 (commit 9f3c2ab) by ci-bot")
        self._emit(self.start + timedelta(minutes=150), "notification-service", "INFO",
                   "Deployed notification-service version 1.8.3 (commit 77d01be) by ci-bot")

    def kafka(self) -> None:
        i5 = next(i for i in INCIDENTS if i["id"] == "I5")
        t = self.start + timedelta(minutes=i5["start_min"])
        stop = self.start + timedelta(minutes=i5["end_min"])
        while t < stop:
            took = self.rng.randint(301000, 480000)
            self._emit(t, "order-service", "WARN",
                       f"Processing of batch of 500 order events took {took}ms")
            self._emit(self._after(t, 40), "order-service", "ERROR",
                       "Offset commit failed for consumer group order-events-processor",
                       stack=KAFKA_STACK, label="I5")
            t += timedelta(seconds=self.rng.uniform(15, 25))

    def run(self) -> list[Event]:
        t = self.start
        while True:
            t += timedelta(seconds=self.rng.expovariate(1.0))
            if t >= self.end:
                break
            r = self.rng.random()
            if r < 0.60:
                self.browse(t)
            elif r < 0.75:
                self.login(t)
            else:
                self.order(t)
        self.background()
        self.kafka()
        self.events.sort(key=lambda e: e.ts)
        return self.events


def _iso(ts: datetime) -> str:
    return ts.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _text_line(e: Event) -> list[str]:
    head = f"{e.ts:%Y-%m-%d %H:%M:%S},{e.ts.microsecond // 1000:03d} {e.level:<5} [{e.service}]"
    if e.trace:
        head += f" [trace={e.trace}]"
    lines = [f"{head} {e.msg}"]
    if e.stack:
        lines.extend(e.stack.splitlines())
    return lines


def write_logs(out_dir: str | Path, seed: int = 7) -> dict:
    """Generate logs into `out_dir`. Returns the ground-truth dict (also saved)."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    events = Simulator(seed=seed).run()

    by_service: dict[str, list[Event]] = {}
    for e in events:
        by_service.setdefault(e.service, []).append(e)

    labels: dict[str, str] = {}
    total_lines = 0
    for service, evs in sorted(by_service.items()):
        name = f"{service}.log"
        lines: list[str] = []
        for e in evs:
            line_no = len(lines) + 1
            if service in TEXT_SERVICES:
                lines.extend(_text_line(e))
            else:
                obj = {"timestamp": _iso(e.ts), "level": e.level, "service": service,
                       "message": e.msg}
                if e.trace:
                    obj["trace_id"] = e.trace
                if e.stack:
                    obj["stack"] = e.stack
                lines.append(json.dumps(obj))
            if e.label:
                labels[f"{name}:{line_no}"] = e.label
        (out / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
        total_lines += len(lines)

    truth = {
        "seed": seed,
        "start": _iso(START),
        "duration_min": DURATION_MIN,
        "total_lines": total_lines,
        "incidents": INCIDENTS,
        "labels": labels,
    }
    (out / "ground_truth.json").write_text(json.dumps(truth, indent=1), encoding="utf-8")
    return truth
