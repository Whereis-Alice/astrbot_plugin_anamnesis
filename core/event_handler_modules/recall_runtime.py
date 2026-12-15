"""Bounded, ephemeral state for automatic recall diagnostics and follow-ups."""

from __future__ import annotations

import copy
import inspect
import json
import math
import re
import time
from collections import OrderedDict, deque
from dataclasses import dataclass

from ..recall_persona import persona_matches
from ..retrieval.hybrid_retriever import HybridResult


def bounded_int(value, default: int, minimum: int, maximum: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        return max(minimum, min(maximum, int(value)))
    except (ValueError, TypeError, OverflowError):
        return default


def session_options(config, session_id: str):
    factory = getattr(config, "for_session", None)
    return factory(session_id) if callable(factory) else config


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _metadata(value) -> dict:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def is_short_followup(query: str) -> bool:
    """Only unambiguous continuations qualify; entity/time queries search afresh."""
    if not isinstance(query, str) or len(query) > 80:
        return False
    normalized = re.sub(r"[\s，。！？?!.、,]", "", query).casefold()
    return normalized in {
        "然后呢", "后来呢", "接着呢", "之后呢", "再后来呢", "那后来呢",
        "那然后呢", "那之后呢", "那他呢", "那她呢", "那它呢", "还有呢",
        "还有吗", "继续", "继续说", "接着说", "详细说说", "展开说说",
        "再说说", "为什么呢", "为啥呢", "那怎么办", "那怎么做",
        "andthen", "whatnext", "whathappenednext", "tellmemore", "continue",
    }


@dataclass(frozen=True)
class RecallBoundary:
    session_id: str
    sender_id: str
    persona_id: str | None
    memory_scope: str | None
    persona_filtered: bool
    conversation_id: str
    revision: int


@dataclass(frozen=True)
class MemoryReference:
    memory_id: int
    session_id: str | None
    persona_id: str | None
    source_session_id: str | None


@dataclass(frozen=True)
class ContinuityEntry:
    references: tuple[MemoryReference, ...]
    created_at: float
    turns: int


@dataclass(frozen=True)
class RecallLease:
    boundary: RecallBoundary
    serial: int
    previous: ContinuityEntry | None


class RecallRuntime:
    """Never persists memory bodies or runtime state across plugin reloads."""

    def __init__(self, config):
        self.config = config
        self._slots: OrderedDict[tuple[str, str], tuple[RecallBoundary, int, ContinuityEntry | None]] = OrderedDict()
        self._serial = 0
        self._traces: deque[dict] = deque()

    def clear(self, session_id: str | None = None) -> None:
        if session_id is None:
            self._slots.clear()
            self._traces.clear()
        else:
            for base in list(self._slots):
                if base[0] == session_id:
                    self._slots.pop(base, None)
            self._traces = deque(row for row in self._traces if row["session_id"] != session_id)

    def clear_continuity(self, session_id: str) -> None:
        for base in list(self._slots):
            if base[0] == session_id:
                self._slots.pop(base, None)

    def begin(self, boundary: RecallBoundary, *, ttl: int, max_turns: int) -> RecallLease:
        now = time.monotonic()
        base = (boundary.session_id, boundary.sender_id)
        old = self._slots.pop(base, None)
        previous = old[2] if old and old[0] == boundary else None
        if previous and (now - previous.created_at > ttl or previous.turns >= max_turns):
            previous = None
        self._serial += 1
        self._slots[base] = (boundary, self._serial, previous)
        while len(self._slots) > 256:
            self._slots.popitem(last=False)
        return RecallLease(boundary, self._serial, previous)

    def current(self, lease: RecallLease) -> bool:
        row = self._slots.get((lease.boundary.session_id, lease.boundary.sender_id))
        return bool(row and row[0] == lease.boundary and row[1] == lease.serial)

    def finish(self, lease: RecallLease, memories: list, emitted_ids: list, *, followup: bool) -> None:
        if not self.current(lease):
            return
        base = (lease.boundary.session_id, lease.boundary.sender_id)
        emitted = set(emitted_ids)
        references = tuple(
            MemoryReference(item.doc_id, item.metadata.get("session_id"),
                            item.metadata.get("persona_id"), item.metadata.get("source_session_id"))
            for item in memories
            if isinstance(item.doc_id, int) and not isinstance(item.doc_id, bool)
            and item.doc_id in emitted and isinstance(item.metadata, dict)
        )[:20]
        if not references or followup and lease.previous is None:
            self._slots.pop(base, None)
            return
        entry = ContinuityEntry(
            references,
            lease.previous.created_at if followup else time.monotonic(),
            lease.previous.turns + 1 if followup else 0,
        )
        self._slots[base] = (lease.boundary, lease.serial, entry)

    def abandon(self, lease: RecallLease | None) -> None:
        if lease is not None and self.current(lease):
            self._slots.pop((lease.boundary.session_id, lease.boundary.sender_id), None)

    def record(self, trace: dict) -> None:
        options = session_options(self.config, trace["session_id"])
        if not options.get("recall_engine.trace_enabled", True):
            self._traces = deque(row for row in self._traces if row["session_id"] != trace["session_id"])
            return
        limit = bounded_int(self.config.get("recall_engine.trace_max_entries", 100), 100, 0, 1000)
        if limit <= 0:
            self._traces.clear()
            return
        self._traces.append(copy.deepcopy(trace))
        while len(self._traces) > limit:
            self._traces.popleft()

    def traces(self, session_id: str | None = None, limit: int = 50) -> list[dict]:
        count = bounded_int(limit, 50, 1, 1000)
        return copy.deepcopy(self._visible_traces(session_id)[:count])

    def _visible_traces(self, session_id: str | None) -> list[dict]:
        limit = bounded_int(self.config.get("recall_engine.trace_max_entries", 100), 100, 0, 1000)
        self._traces = deque(row for row in self._traces
                             if session_options(self.config, row["session_id"]).get("recall_engine.trace_enabled", True))
        while len(self._traces) > limit:
            self._traces.popleft()
        return [row for row in reversed(self._traces)
                if session_id is None or row["session_id"] == session_id]

    def trace_overview(self, session_id: str | None, limit: int) -> dict:
        """Expose trace counts without copying every candidate or query."""
        rows = self._visible_traces(session_id)
        maximum = bounded_int(self.config.get("recall_engine.trace_max_entries", 100), 100, 0, 1000)
        options = session_options(self.config, session_id) if session_id else self.config
        return {
            "enabled": bool(maximum and (rows or options.get("recall_engine.trace_enabled", True))),
            "max_entries": maximum,
            "total_records": len(rows),
            "traces": copy.deepcopy(rows[:limit]),
        }

    def citing_traces(self, memory_id: int) -> list[dict]:
        """Return only the identifying fields for recent hits, excluding queries."""
        hits = []
        for row in self._visible_traces(None):
            if memory_id in row.get("injected_ids", ()) or any(
                item.get("id") == memory_id for item in row.get("candidates", ())
            ):
                hits.append({key: row.get(key) for key in ("id", "timestamp", "status", "reason")})
                if len(hits) == 10:
                    break
        return hits


async def recall_boundary(context, manager, event, req, persona_id, memory_scope, persona_filtered):
    """Missing branch/revision information disables reuse rather than guessing."""
    session_id = _text(getattr(event, "unified_msg_origin", None))
    sender_getter = getattr(event, "get_sender_id", None)
    sender_id = _text(sender_getter()) if callable(sender_getter) else ""
    conversation_id = _text(getattr(getattr(req, "conversation", None), "cid", None))
    conversation_id = conversation_id or _text(getattr(req, "conversation_id", None))
    getter = getattr(getattr(context, "conversation_manager", None), "get_curr_conversation_id", None)
    if callable(getter):
        value = getter(session_id)
        if inspect.isawaitable(value):
            value = await value
        current_conversation_id = _text(value)
        if conversation_id and current_conversation_id and conversation_id != current_conversation_id:
            return None
        conversation_id = current_conversation_id or conversation_id
    reader = getattr(manager, "get_session_revision", None)
    if not session_id or not sender_id or not conversation_id or not callable(reader):
        return None
    revision = reader(session_id)
    if inspect.isawaitable(revision):
        revision = await revision
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 0:
        return None
    return RecallBoundary(session_id, sender_id, persona_id, memory_scope,
                          bool(persona_filtered), conversation_id, revision)


async def read_continuity_memories(engine, lease: RecallLease, max_memories: int) -> list:
    """Re-read IDs through the same parent/atom lifecycle and retrieval policy."""
    getter = getattr(engine, "get_memory", None)
    lifecycle = getattr(engine, "filter_recall_lifecycle", None)
    policy = getattr(engine, "_filter_by_retrieval_policy", None)
    if lease.previous is None or not callable(getter) or not callable(lifecycle) or not callable(policy):
        return []
    boundary, results = lease.boundary, []
    for reference in lease.previous.references[:max_memories]:
        row = await getter(reference.memory_id)
        if not isinstance(row, dict):
            continue
        metadata = _metadata(row.get("metadata"))
        if str(metadata.get("status") or "active") != "active":
            continue
        if any(metadata.get(field) != getattr(reference, field)
               for field in ("session_id", "persona_id", "source_session_id")):
            continue
        if boundary.memory_scope is not None and metadata.get("session_id") != boundary.memory_scope:
            continue
        if boundary.persona_filtered and not persona_matches(metadata.get("persona_id"), boundary.persona_id):
            continue
        content = row.get("text")
        if not isinstance(content, str) or not content.strip():
            continue
        results.append(HybridResult(reference.memory_id, 0.0, 0.0, None, None,
                                    content, metadata, {"followup_continuity": 1.0}))
    results = await lifecycle(results)
    results = policy(results)
    # The lifecycle read may race a scope migration; validate its refreshed output.
    return [row for row in results if
            (boundary.memory_scope is None or row.metadata.get("session_id") == boundary.memory_scope)
            and (not boundary.persona_filtered or persona_matches(row.metadata.get("persona_id"), boundary.persona_id))]


def trace_candidates(memories: list) -> list[dict]:
    def number(value):
        return round(float(value), 6) if isinstance(value, (int, float)) and math.isfinite(value) else None
    result = []
    for item in memories[:200]:
        scores = getattr(item, "score_breakdown", None)
        scores = scores if isinstance(scores, dict) else {}
        result.append({"id": item.doc_id, "score": number(item.final_score),
                       "scores": {key: number(value) for key, value in scores.items()
                                  if isinstance(key, str)}})
    return result


def merge_continuity(current: list, previous: list, k: int) -> list:
    """Keep current best hits, reserving a bounded tail for the prior evidence."""
    current_by_id = {item.doc_id: item for item in current}
    carried = [current_by_id.get(item.doc_id, item) for item in previous]
    carried_ids = {item.doc_id for item in carried}
    fresh = [item for item in current if item.doc_id not in carried_ids]
    reserve = min(len(carried), max(0, k - 1)) if fresh else min(len(carried), k)
    return (fresh[:max(0, k - reserve)] + carried[:reserve])[:k]
