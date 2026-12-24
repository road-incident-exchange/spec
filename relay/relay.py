#!/usr/bin/env python3
"""Reference relay of Road Presence Exchange 0.1 (draft). See ../PRESENCE.md.

It keeps presences in memory for 30 seconds and gives them back cell by cell. It writes no position, no
identifier, no key and no network address anywhere. Python 3.10 or later, standard library only.
"""

from __future__ import annotations

import hmac
import json
import os
import random
import re
import socket
import sys
import threading
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FORMAT = "road-presence-exchange"
VERSION = "0.1"
CELL_DEGREES = 0.1
KINDS = ("cyclist", "pedestrian", "horse_rider", "other")
MEMBERS = {"id", "kind", "lat", "lon", "heading", "speed", "count", "age_ms", "end"}
ID_FORM = re.compile(r"[A-Za-z0-9_-]{22,64}")
DISCLAIMER = ("Information only. A presence shows that a phone said it was there a few seconds ago. No alert does not "
              "mean that the road is clear: most road users are not shown. Presences are not verified and may be wrong.")
PRIVACY = ("Presences are kept in memory for 30 seconds and nowhere else. Identifiers no longer accepted and the "
           "counters of network addresses stay in memory for 10 minutes at most. No position, identifier or network "
           "address is written to any log or file.")
CELL_PATH = re.compile(r"cells/(0|[1-9][0-9]{0,3})/(0|[1-9][0-9]{0,3})\.json")
SWEEP_EVERY_S = 5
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
    ids_per_address: int = 200       # living identifiers one network address may hold; 0: no limit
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
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise Refused(422, reason)           # the range also refuses NaN, the infinities and whole numbers of any size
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
        if len(message) != 2:
            raise Refused(422, "a withdrawal carries id and end only")
        return {"id": ident, "end": True}
    if message.get("kind") not in KINDS or not isinstance(message["kind"], str):
        raise Refused(422, "kind is missing or not known")
    out = {"id": ident, "kind": message["kind"],
           "lat": round(_number(message.get("lat"), -90, 90, "lat is missing or out of range"), 4) + 0.0,
           "lon": round(_number(message.get("lon"), -180, 180, "lon is missing or out of range"), 4) + 0.0}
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
        self._retired: dict[str, float] = {}             # identifier no longer accepted -> when to forget it
        self._swept = float("-inf")                      # when the store was last swept because it was full
        self._ids: dict[str, set[str]] = {}              # network address -> its living identifiers
        self._posts: dict[str, deque] = {}               # network address -> times of its last messages

    def put(self, message: dict, address: str) -> None:
        limits = self.limits
        with self._lock:
            now = self._clock()
            self._count_post(address, now)
            ident = message["id"]
            known = self._by_id.get(ident)
            if known is not None and now - known.fix >= limits.ttl_s:
                self._drop(ident, known, now)
                known = None
            if message.get("end"):
                if known is not None:
                    self._drop(ident, known, now)
                return
            if known is None:
                if self._retired.get(ident, 0) > now:
                    raise Refused(410, "this id was used before: draw another")
                if len(self._by_id) >= limits.max_presences or len(self._retired) >= 4 * limits.max_presences:
                    if now - self._swept >= 1:           # at most one sweep a second, however many are refused
                        self._swept = now
                        self._sweep(now)
                    if len(self._by_id) >= limits.max_presences or len(self._retired) >= 4 * limits.max_presences:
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
                   if now - p.fix < self.limits.ttl_s]
        self._shuffle(out)
        return out

    def sweep(self) -> int:
        """Forgets what has expired; returns how many presences are alive."""
        with self._lock:
            return self._sweep(self._clock())

    def _sweep(self, now: float) -> int:
        for ident, presence in [(i, p) for i, p in self._by_id.items() if now - p.fix >= self.limits.ttl_s]:
            self._drop(ident, presence, now)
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

    def _drop(self, ident: str, presence: _Presence, now: float) -> None:
        """Forgets a presence. Its id is not accepted again: a sender that comes back draws another."""
        del self._by_id[ident]
        self._retired[ident] = now + self.limits.id_life_s
        self._leave_cell(ident, presence)
        mine = self._ids.get(presence.address)
        if mine is not None:
            mine.discard(ident)
            if not mine:
                del self._ids[presence.address]


# --- settings --------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Config:
    operator_name: str
    operator_contact: str
    host: str = "127.0.0.1"
    port: int = 8086
    prefix: str = "/presence/v0/"
    bbox: tuple[float, float, float, float] | None = None
    countries: tuple[str, ...] = ()
    keys: frozenset = frozenset()
    trust_forwarded: bool = False
    limits: Limits = field(default_factory=Limits)

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> "Config":
        """The settings from PRESENCE_* variables. A `ValueError` names the variable at fault, never its value."""
        def text(name, default=None):
            value = environ.get(name, "").strip()
            if value:
                return value
            if default is None:
                raise ValueError(f"{name} is required")
            return default

        def whole(name, default, low=0, high=10**9):
            value = text(name, str(default))
            if not value.isascii() or not value.isdigit() or not low <= int(value) <= high:
                raise ValueError(f"{name} must be a whole number from {low} to {high}")
            return int(value)

        prefix = text("PRESENCE_PREFIX", "/presence/v0/")
        if not re.fullmatch(r"/([A-Za-z0-9_.-]+/?)*", prefix) or ".." in prefix:
            raise ValueError("PRESENCE_PREFIX must be a folder such as /presence/v0/")
        bbox = None
        if environ.get("PRESENCE_BBOX", "").strip():
            try:
                west, south, east, north = (float(part) for part in environ["PRESENCE_BBOX"].split(","))
                if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
                    raise ValueError
            except ValueError:
                raise ValueError("PRESENCE_BBOX must be west,south,east,north in degrees") from None
            bbox = (west, south, east, north)
        countries = tuple(part.strip() for part in environ.get("PRESENCE_COUNTRIES", "").split(",") if part.strip())
        if any(not re.fullmatch(r"[A-Z]{2}", country) for country in countries):
            raise ValueError("PRESENCE_COUNTRIES must be a list of two-letter codes such as FR,BE")
        forwarded = text("PRESENCE_TRUST_FORWARDED", "off")
        if forwarded not in ("on", "off"):
            raise ValueError("PRESENCE_TRUST_FORWARDED must be on or off")
        keys = frozenset()
        if environ.get("PRESENCE_KEYS_FILE", "").strip():
            try:
                with open(environ["PRESENCE_KEYS_FILE"].strip(), encoding="utf-8") as file:
                    keys = frozenset(line.strip() for line in file if line.strip() and not line.lstrip().startswith("#"))
            except (OSError, UnicodeError):
                raise ValueError("PRESENCE_KEYS_FILE cannot be read") from None
            if not keys or any(not re.fullmatch(r"[A-Za-z0-9._~+/=-]{16,200}", key) for key in keys):
                raise ValueError("PRESENCE_KEYS_FILE must hold one key per line, 16 to 200 characters, "
                                 "letters, digits and ._~+/=-")
        defaults = Limits()
        limits = replace(defaults,
                         ids_per_address=whole("PRESENCE_IDS_PER_ADDRESS", defaults.ids_per_address),
                         posts_per_minute=whole("PRESENCE_POSTS_PER_MINUTE", defaults.posts_per_minute),
                         max_presences=whole("PRESENCE_MAX_PRESENCES", defaults.max_presences, low=1))
        return cls(operator_name=text("PRESENCE_OPERATOR_NAME"), operator_contact=text("PRESENCE_OPERATOR_CONTACT"),
                   host=text("PRESENCE_HOST", "127.0.0.1"), port=whole("PRESENCE_PORT", 8086, high=65535),
                   prefix=prefix if prefix.endswith("/") else prefix + "/", bbox=bbox, countries=countries, keys=keys,
                   trust_forwarded=forwarded == "on", limits=limits)


def _utc(now: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))


def index_document(config: Config, now: float) -> dict:
    limits = config.limits
    coverage = {}
    if config.countries:
        coverage["countries"] = list(config.countries)
    if config.bbox:
        coverage["bbox"] = list(config.bbox)
    return {"format": FORMAT, "version": VERSION, "generated": _utc(now),
            "operator": {"name": config.operator_name, "contact": config.operator_contact}, "coverage": coverage,
            "cell_degrees": CELL_DEGREES, "ttl": limits.ttl_s,
            "limits": {"max_fix_age_ms": limits.max_fix_age_ms, "min_interval_s": limits.min_interval_s,
                       "id_life_s": limits.id_life_s, "max_body_bytes": limits.max_body},
            "write": "key" if config.keys else "open", "disclaimer": DISCLAIMER, "privacy": PRIVACY}


# --- over HTTP -------------------------------------------------------------------------------------------------------

class _Handler(BaseHTTPRequestHandler):
    server_version = "presence-relay"
    sys_version = ""

    def setup(self):
        self.timeout = self.server.request_timeout       # for one read; the whole request has a deadline too
        super().setup()

    def log_message(self, format, *args):       # noqa: A002 - nothing about a request is ever written
        pass

    def send_error(self, code, message=None, explain=None):
        """The refusals of the base class (bad request line, unknown method), without repeating what was sent."""
        self.close_connection = True
        self._send(code, {"error": HTTPStatus(code).phrase.lower()})

    def _send(self, status: int, doc=None, *, cache: bool = False, extra: dict | None = None) -> None:
        raw = b"" if doc is None else json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.send_response_only(status)
        if doc is not None:
            self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Access-Control-Allow-Origin", "*")
        if cache:
            self.send_header("Cache-Control", "public, max-age=2")
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if getattr(self, "command", None) != "HEAD":
            self.wfile.write(raw)

    def _handle(self) -> None:
        try:
            self._answer()
        except Refused as refusal:
            self._send(refusal.status, {"error": refusal.reason})
        except OSError:                          # the other side left or stalled: nothing to say, nothing to write
            self.close_connection = True
        except Exception as error:               # noqa: BLE001 - one fixed line, the class of the error and no more
            sys.stderr.write(f"relay: a request failed ({type(error).__name__})\n")
            self.close_connection = True
            try:
                self._send(500, {"error": "the relay failed"})
            except OSError:
                pass

    do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _handle

    def _answer(self) -> None:
        config, store = self.server.config, self.server.store
        if not self.path.startswith(config.prefix) or "?" in self.path or "#" in self.path:
            raise Refused(404, "not found")
        rest = self.path[len(config.prefix):]
        cell = CELL_PATH.fullmatch(rest)
        if cell is not None and not (int(cell[1]) <= 3599 and int(cell[2]) <= 1799):
            cell = None
        if rest != "presence" and rest != "index.json" and cell is None:
            raise Refused(404, "not found")
        allowed = ("POST",) if rest == "presence" else ("GET", "HEAD")
        if self.command == "OPTIONS":
            return self._send(204, extra={"Access-Control-Allow-Methods": "GET, POST",
                                          "Access-Control-Allow-Headers": "Authorization, Content-Type"})
        if self.command not in allowed:
            raise Refused(405, "method not allowed")
        if rest == "index.json":
            return self._send(200, index_document(config, time.time()), cache=True)
        if cell is not None:
            return self._send(200, {"format": FORMAT, "version": VERSION, "generated": _utc(time.time()),
                                    "ttl": config.limits.ttl_s, "presences": store.cell(int(cell[1]), int(cell[2]))},
                              cache=True)
        self.close_connection = True
        if config.keys:
            scheme, _, given = self.headers.get("Authorization", "").partition(" ")
            given = given.strip().encode("utf-8", "replace")
            if scheme.lower() != "bearer" or not any([hmac.compare_digest(given, key.encode()) for key in config.keys]):
                raise Refused(401, "a write key is required")
        length = self.headers.get("Content-Length", "")
        if not length.isascii() or not length.isdigit():
            raise Refused(411, "Content-Length is required")
        if len(length) > 9:
            raise Refused(413, "the body is too long")
        if int(length) > config.limits.max_body:
            if int(length) <= 65536:
                self.rfile.read(int(length))     # let the sender finish, so that it can read the refusal
            raise Refused(413, "the body is too long")
        body = self.rfile.read(int(length))
        if len(body) < int(length):
            raise Refused(400, "the body is shorter than announced")
        store.put(parse_presence(body, config.limits, config.bbox), self._address())
        self._send(204)

    def _address(self) -> str:
        if self.server.config.trust_forwarded:
            first = self.headers.get("X-Forwarded-For", "").split(",")[0].strip()[:64]
            if first:
                return first
        return self.client_address[0]


class _Server(ThreadingHTTPServer):
    """One thread per connection, at most `max_connections` of them, each cut `request_timeout` after it opened."""
    daemon_threads = True
    request_timeout = 10.0
    max_connections = 512

    def __init__(self, *args, **kwargs):
        self.stopped = threading.Event()
        self._open: dict = {}                    # connection -> when to cut it
        self._open_lock = threading.Lock()
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        with self._open_lock:
            full = len(self._open) >= self.max_connections
            if not full:
                self._open[request] = time.monotonic() + self.request_timeout
        if full:
            return super().shutdown_request(request)
        super().process_request(request, client_address)

    def shutdown_request(self, request):
        with self._open_lock:
            self._open.pop(request, None)
        super().shutdown_request(request)

    def cut_overdue(self) -> None:
        """Closes the connections past their deadline, whatever they were doing: a slow sender holds no thread."""
        now = time.monotonic()
        with self._open_lock:
            overdue = [request for request, deadline in self._open.items() if deadline <= now]
        for request in overdue:
            try:
                request.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    request_queue_size = 128                 # the default of 5 resets connections as soon as senders arrive together

    def handle_error(self, request, client_address):
        pass                                     # a broken connection: nothing is written about it

    def server_close(self):
        self.stopped.set()
        super().server_close()


def make_server(config: Config, store: Store, request_timeout: float = 10.0,
                max_connections: int = 512) -> ThreadingHTTPServer:
    server = _Server((config.host, config.port), _Handler)
    server.config, server.store = config, store
    server.request_timeout, server.max_connections = request_timeout, max_connections

    def sweeping():
        swept = time.monotonic()
        while not server.stopped.wait(min(1.0, request_timeout / 4)):
            server.cut_overdue()
            if time.monotonic() - swept >= SWEEP_EVERY_S:
                swept = time.monotonic()
                store.sweep()

    threading.Thread(target=sweeping, daemon=True).start()
    return server


def main(argv=None) -> int:
    try:
        config = Config.from_env(os.environ)
    except ValueError as error:
        print(f"relay: {error}", file=sys.stderr)
        return 2
    try:
        server = make_server(config, Store(config.limits))
    except OSError as error:
        print(f"relay: cannot listen on PRESENCE_HOST and PRESENCE_PORT ({error.strerror or type(error).__name__})",
              file=sys.stderr)
        return 2
    print(f"relay: listening on port {server.server_address[1]}, folder {config.prefix}, "
          f"write {'key' if config.keys else 'open'}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
