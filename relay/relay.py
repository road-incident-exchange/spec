#!/usr/bin/env python3
"""Reference relay of Road Presence Exchange 0.1 (draft). See ../PRESENCE.md.

It keeps presences in memory for 30 seconds and gives them back cell by cell. It writes no position, no
identifier, no key and no network address anywhere. Python 3.10 or later, standard library only.
"""

from __future__ import annotations

import json
import math
import random
import re
import threading
import time
from collections import deque
from dataclasses import dataclass

FORMAT = "road-presence-exchange"
VERSION = "0.1"
CELL_DEGREES = 0.1
KINDS = ("cyclist", "pedestrian", "horse_rider", "other")
MEMBERS = {"id", "kind", "lat", "lon", "heading", "speed", "count", "age_ms", "end"}
ID_FORM = re.compile(r"[A-Za-z0-9_-]{22,64}")
WHOLE = {"heading": (0, 359), "speed": (0, 99), "count": (1, 50)}      # optional whole numbers and their range


class Refused(Exception):
    """A message or a request the relay does not accept. `reason` is a fixed text: it never repeats what was sent."""

    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass(frozen=True)
class Limits:
    ttl_s: int = 30
    max_fix_age_ms: int = 10_000
    min_interval_s: float = 2.0
    id_life_s: int = 600
    max_body: int = 512
    max_presences: int = 100_000
    ids_per_address: int = 50        # living identifiers one network address may hold; 0: no limit
    posts_per_minute: int = 600      # messages one network address may send in a minute; 0: no limit


def cell_of(lat: float, lon: float) -> tuple[int, int]:
    """The cell of a position. Computed on ten-thousandths of a degree so that a border never slips by rounding."""
    x = round((lon + 180) * 10000) // 1000
    y = round((lat + 90) * 10000) // 1000
    return min(3599, max(0, x)), min(1799, max(0, y))


# --- one message -----------------------------------------------------------------------------------------------------

def _unique(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError
    return out


def _not_json(_name):
    raise ValueError


def _number(value, low: float, high: float, reason: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or not low <= value <= high:
        raise Refused(422, reason)
    return value


def _whole(value, low: int, high: int, reason: str) -> int:
    value = _number(value, low, high, reason)
    if value != int(value):
        raise Refused(422, reason)
    return int(value)


def parse_presence(body: bytes, limits: Limits, bbox: tuple[float, float, float, float] | None) -> dict:
    """The checked message, positions rounded and defaults filled; `Refused` (413 or 422) says what is wrong."""
    if len(body) > limits.max_body:
        raise Refused(413, "the body is too long")
    try:
        message = json.loads(body.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_not_json)
    except (ValueError, RecursionError):
        raise Refused(422, "the body is not JSON") from None
    if not isinstance(message, dict):
        raise Refused(422, "the body is not an object")
    if set(message) - MEMBERS:
        raise Refused(422, "a member is not known")
    ident = message.get("id")
    if not isinstance(ident, str) or not ID_FORM.fullmatch(ident):
        raise Refused(422, "id is missing or not of the form required")
    if not isinstance(message.get("end", False), bool):
        raise Refused(422, "end must be true or false")
    if message.get("end"):
        return {"id": ident, "end": True}
    if message.get("kind") not in KINDS or not isinstance(message["kind"], str):
        raise Refused(422, "kind is missing or not known")
    out = {"id": ident, "kind": message["kind"],
           "lat": round(_number(message.get("lat"), -90, 90, "lat is missing or out of range"), 4),
           "lon": round(_number(message.get("lon"), -180, 180, "lon is missing or out of range"), 4)}
    for name, (low, high) in WHOLE.items():
        if name in message:
            out[name] = _whole(message[name], low, high, f"{name} is not a whole number in range")
    out.setdefault("count", 1)
    out["age_ms"] = _whole(message.get("age_ms", 0), 0, limits.max_fix_age_ms, "age_ms is out of range")
    if bbox is not None:
        west, south, east, north = bbox
        if not (west <= out["lon"] <= east and south <= out["lat"] <= north):
            raise Refused(422, "the position is outside the coverage of this relay")
    return out


# --- the memory ------------------------------------------------------------------------------------------------------

class _Presence:
    __slots__ = ("first", "last", "fix", "cell", "public", "address")


class Store:
    """The presences alive now. Nothing here is ever written anywhere; identifiers stay inside."""

    def __init__(self, limits: Limits, clock=time.monotonic, shuffle=random.shuffle):
        self.limits = limits
        self._clock = clock
        self._shuffle = shuffle
        self._lock = threading.Lock()
        self._by_id: dict[str, _Presence] = {}
        self._cells: dict[tuple[int, int], dict[str, _Presence]] = {}
        self._retired: dict[str, float] = {}             # identifier past its life -> when to forget it
        self._ids: dict[str, set[str]] = {}              # network address -> its living identifiers
        self._posts: dict[str, deque] = {}               # network address -> times of its last messages

    def put(self, message: dict, address: str) -> None:
        limits = self.limits
        with self._lock:
            now = self._clock()
            self._count_post(address, now)
            ident = message["id"]
            known = self._by_id.get(ident)
            if known is not None and now - known.last >= limits.ttl_s:
                self._drop(ident, known)
                known = None
            if message.get("end"):
                if known is not None:
                    self._drop(ident, known)
                return
            if known is None:
                if self._retired.get(ident, 0) > now:
                    raise Refused(410, "this id is too old: draw another")
                if len(self._by_id) >= limits.max_presences and self._sweep(now) >= limits.max_presences:
                    raise Refused(503, "the relay is full")
                mine = self._ids.setdefault(address, set())
                if limits.ids_per_address and len(mine) >= limits.ids_per_address:
                    raise Refused(429, "too many identifiers from this address")
                known = _Presence()
                known.first = now
                known.address = address
                known.cell = None
                mine.add(ident)
                self._by_id[ident] = known
            else:
                if now - known.first >= limits.id_life_s:
                    self._retired[ident] = now + limits.id_life_s
                    raise Refused(410, "this id is too old: draw another")
                if now - known.last < limits.min_interval_s:
                    raise Refused(429, "too soon after the previous message")
            cell = cell_of(message["lat"], message["lon"])
            if known.cell != cell:
                self._leave_cell(ident, known)
                self._cells.setdefault(cell, {})[ident] = known
                known.cell = cell
            known.last = now
            known.fix = now - message["age_ms"] / 1000
            known.public = {name: message[name] for name in ("kind", "lat", "lon", "heading", "speed", "count")
                            if name in message}

    def cell(self, x: int, y: int) -> list[dict]:
        with self._lock:
            now = self._clock()
            out = [{**p.public, "age": max(0, int(now - p.fix))} for p in self._cells.get((x, y), {}).values()
                   if now - p.last < self.limits.ttl_s]
        self._shuffle(out)
        return out

    def sweep(self) -> int:
        """Forgets what has expired; returns how many presences are alive."""
        with self._lock:
            return self._sweep(self._clock())

    def _sweep(self, now: float) -> int:
        for ident, presence in [(i, p) for i, p in self._by_id.items() if now - p.last >= self.limits.ttl_s]:
            self._drop(ident, presence)
        for ident in [i for i, until in self._retired.items() if until <= now]:
            del self._retired[ident]
        for address in [a for a, times in self._posts.items() if not times or now - times[-1] >= 60]:
            del self._posts[address]
        return len(self._by_id)

    def _count_post(self, address: str, now: float) -> None:
        if not self.limits.posts_per_minute:
            return
        times = self._posts.setdefault(address, deque())
        while times and now - times[0] >= 60:
            times.popleft()
        if len(times) >= self.limits.posts_per_minute:
            raise Refused(429, "too many messages from this address")
        times.append(now)

    def _leave_cell(self, ident: str, presence: _Presence) -> None:
        inside = self._cells.get(presence.cell)
        if inside is not None:
            inside.pop(ident, None)
            if not inside:
                del self._cells[presence.cell]

    def _drop(self, ident: str, presence: _Presence) -> None:
        del self._by_id[ident]
        self._leave_cell(ident, presence)
        mine = self._ids.get(presence.address)
        if mine is not None:
            mine.discard(ident)
            if not mine:
                del self._ids[presence.address]
