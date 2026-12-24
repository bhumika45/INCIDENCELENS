"""Find abnormal episodes in error groups.

Time is cut into fixed windows (default 5 minutes). The baseline is the mean
count over the previous `baseline_windows` windows. A window opens an incident
when its count is
  * at least `min_count`,
  * at least `spike_factor` times the baseline, and
  * statistically surprising: if errors arrived at the baseline rate (a Poisson
    process), a count this high would happen with probability below `alpha`.
The last rule stops low-rate background errors from alerting on random bursts.
The incident is a "new_error" if the group never appeared before, otherwise a
"spike". It stays open while counts stay elevated (one quiet window allowed).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from .models import ErrorGroup, Incident


@dataclass
class DetectorConfig:
    window_minutes: int = 5
    baseline_windows: int = 12
    min_count: int = 5
    spike_factor: float = 4.0
    alpha: float = 1e-3


@lru_cache(maxsize=4096)
def poisson_threshold(lam: float, alpha: float) -> int:
    """Smallest k with P(X >= k) < alpha for X ~ Poisson(lam)."""
    lam = max(lam, 0.1)
    term = math.exp(-lam)  # P(X = 0)
    cdf, k = 0.0, 0
    while True:
        if 1.0 - cdf < alpha:  # P(X >= k) = 1 - P(X <= k-1)
            return k
        cdf += term
        k += 1
        term *= lam / k


def _floor(ts: datetime, width: timedelta) -> datetime:
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    return epoch + ((ts - epoch) // width) * width


def detect_incidents(groups: list[ErrorGroup], cfg: DetectorConfig | None = None) -> list[Incident]:
    cfg = cfg or DetectorConfig()
    all_ts = [r.ts for g in groups for r in g.records]
    if not all_ts:
        return []
    width = timedelta(minutes=cfg.window_minutes)
    start = _floor(min(all_ts), width)
    n = int((max(all_ts) - start) // width) + 1

    incidents: list[Incident] = []
    for g in groups:
        counts = [0] * n
        by_window: list[list] = [[] for _ in range(n)]
        for r in g.records:
            k = int((r.ts - start) // width)
            counts[k] += 1
            by_window[k].append(r)

        i = 0
        while i < n:
            base = counts[max(0, i - cfg.baseline_windows): i]
            mean = sum(base) / len(base) if base else 0.0
            threshold = max(cfg.min_count, cfg.spike_factor * mean,
                            poisson_threshold(round(mean, 2), cfg.alpha))
            if counts[i] < threshold:
                i += 1
                continue

            keep_open = max(1.0, cfg.min_count / 2, mean * 1.5)
            j = i
            while j + 1 < n:
                if counts[j + 1] >= keep_open:
                    j += 1
                elif j + 2 < n and counts[j + 2] >= keep_open:  # allow one quiet window
                    j += 2
                else:
                    break

            recs = [r for k in range(i, j + 1) for r in by_window[k]]
            lo, hi = max(0, i - 6), min(n, j + 4)
            incidents.append(Incident(
                id=f"INC-{g.id}-{i}",
                group=g,
                kind="spike" if sum(counts[:i]) > 0 else "new_error",
                start=min(r.ts for r in recs),
                end=max(r.ts for r in recs),
                total=len(recs),
                peak=max(counts[i: j + 1]),
                baseline_per_window=round(mean, 2),
                timeline=[(start + k * width, counts[k]) for k in range(lo, hi)],
                records=recs,
            ))
            i = j + 1
    incidents.sort(key=lambda x: x.start)
    return incidents


def heuristic_severity(inc: Incident) -> str:
    if inc.group.level == "FATAL" or inc.total >= 300:
        return "critical"
    if inc.total >= 100 or inc.related:
        return "high"
    if inc.total >= 20:
        return "medium"
    return "low"
