"""Merge incidents in different services that share requests (trace ids).

One failing dependency usually produces errors in every service that calls
it. If two incidents overlap in time and share at least `min_shared` trace ids,
they are the same problem. Inside a merged cluster the root cause is the
incident whose error happens *first* in most shared traces (per-trace causal
ordering); the others become `related` symptoms. One alert is sent per
cluster instead of one per service.
"""

from __future__ import annotations

import re
from datetime import timedelta

from .models import Incident, LogRecord

DEPLOY_RE = re.compile(
    r"\b(deploy(ed|ing|ment)?|rolled out|rollout|released?)\b.*?\bv?(\d+\.\d+(?:\.\d+)?)\b",
    re.IGNORECASE,
)


def _first_ts_by_trace(inc: Incident) -> dict:
    first: dict = {}
    for r in inc.records:
        if r.trace_id and (r.trace_id not in first or r.ts < first[r.trace_id]):
            first[r.trace_id] = r.ts
    return first


def correlate(incidents: list[Incident], min_shared: int = 3,
              max_gap: timedelta = timedelta(minutes=10)) -> list[Incident]:
    n = len(incidents)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    firsts = [_first_ts_by_trace(i) for i in incidents]
    wins = [0] * n
    shared_count: dict[tuple[int, int], int] = {}
    for a in range(n):
        for b in range(a + 1, n):
            ia, ib = incidents[a], incidents[b]
            if ia.start > ib.end + max_gap or ib.start > ia.end + max_gap:
                continue
            shared = firsts[a].keys() & firsts[b].keys()
            if len(shared) < min_shared:
                continue
            parent[find(a)] = find(b)
            shared_count[(a, b)] = shared_count[(b, a)] = len(shared)
            for t in shared:
                if firsts[a][t] <= firsts[b][t]:
                    wins[a] += 1
                else:
                    wins[b] += 1

    clusters: dict[int, list[int]] = {}
    for i in range(n):
        clusters.setdefault(find(i), []).append(i)

    roots: list[Incident] = []
    for members in clusters.values():
        root_idx = max(members, key=lambda i: (wins[i], -incidents[i].start.timestamp()))
        root = incidents[root_idx]
        root.related = sorted((incidents[i] for i in members if i != root_idx), key=lambda x: x.start)
        root.shared_traces = {
            incidents[i].id: shared_count.get((root_idx, i), 0) for i in members if i != root_idx
        }
        roots.append(root)
    roots.sort(key=lambda x: x.start)
    return roots


def find_deploys(records: list[LogRecord]) -> list[LogRecord]:
    return [r for r in records if r.level in ("INFO", "WARN") and DEPLOY_RE.search(r.message)]


def attach_deploys(roots: list[Incident], deploys: list[LogRecord],
                   lookback: timedelta = timedelta(minutes=30)) -> None:
    """Attach deploys of the affected services that happened shortly before an incident."""
    for inc in roots:
        services = {inc.service} | {r.service for r in inc.related}
        inc.deploys = sorted(
            (d for d in deploys
             if d.service in services and inc.start - lookback <= d.ts <= inc.start + timedelta(minutes=1)),
            key=lambda d: d.ts, reverse=True,
        )
