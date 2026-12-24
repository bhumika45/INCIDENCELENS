"""Group error records into templates with a simplified Drain algorithm.

Drain (He et al., ICWS 2017) is the standard online log-parsing algorithm. We
first mask obvious variables (numbers, ids, URLs...), then bucket messages by
service, level, exception type, top stack frame, token count and first token.
Inside a bucket, a message joins the most similar template if at least
`similarity` of its tokens match position by position; the tokens that differ
become `<*>`.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable

from .models import ErrorGroup, LogRecord
from .text import exception_and_frame, mask

ERROR_LEVELS = {"ERROR", "FATAL"}


@dataclass
class _Cluster:
    group: ErrorGroup
    tokens: list[str]


def _similarity(a: list[str], b: list[str]) -> float:
    if not a and not b:
        return 1.0
    same = sum(1 for x, y in zip(a, b) if x == y or x == "<*>")
    return same / max(len(a), len(b))


class TemplateMiner:
    def __init__(self, similarity: float = 0.5):
        self.similarity = similarity
        self._buckets: dict[tuple, list[_Cluster]] = defaultdict(list)
        self.groups: dict[str, ErrorGroup] = {}

    def add(self, rec: LogRecord) -> ErrorGroup:
        exc, frame = exception_and_frame(rec.message, rec.stack)
        tokens = mask(rec.message).split()
        first = tokens[0] if tokens else ""
        if first.startswith("<") or any(ch.isdigit() for ch in first):
            first = "<*>"
        key = (rec.service, rec.level, exc, frame, len(tokens), first)

        best, best_sim = None, -1.0
        for cluster in self._buckets[key]:
            sim = _similarity(cluster.tokens, tokens)
            if sim > best_sim:
                best, best_sim = cluster, sim

        if best is not None and best_sim >= self.similarity:
            best.tokens = [a if a == b else "<*>" for a, b in zip(best.tokens, tokens)]
            best.group.template = " ".join(best.tokens)
            group = best.group
        else:
            template = " ".join(tokens)
            raw = f"{rec.service}|{rec.level}|{exc}|{frame}|{template}"
            gid = hashlib.sha1(raw.encode()).hexdigest()[:8]
            group = ErrorGroup(id=gid, service=rec.service, level=rec.level, template=template,
                               exception=exc, top_frame=frame)
            self._buckets[key].append(_Cluster(group, tokens))
            self.groups[gid] = group
        group.add(rec)
        return group


def group_errors(records: Iterable[LogRecord], similarity: float = 0.5) -> list[ErrorGroup]:
    miner = TemplateMiner(similarity=similarity)
    for rec in records:
        if rec.level in ERROR_LEVELS:
            miner.add(rec)
    return sorted(miner.groups.values(), key=lambda g: g.count, reverse=True)
