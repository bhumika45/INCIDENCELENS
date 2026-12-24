import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from incidentlens.models import LogRecord  # noqa: E402

T0 = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)


def rec(minute: float, msg: str, service: str = "svc", level: str = "ERROR",
        trace: str | None = None, stack: str = "") -> LogRecord:
    return LogRecord(ts=T0 + timedelta(minutes=minute), level=level, service=service,
                     message=msg, stack=stack, trace_id=trace)


@pytest.fixture
def make_rec():
    return rec
