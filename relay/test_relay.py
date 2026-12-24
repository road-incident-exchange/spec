"""Tests of the reference relay. Run: python3 -m unittest discover -s relay"""

import contextlib
import http.client
import io
import json
import socket
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

import relay as r

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import check_directory as cd  # noqa: E402

ID = "p3XkQ9aLm2Zt7VbN4cRy8w"
LIMITS = r.Limits()


def ident(n: int) -> str:
    return f"{n:022d}"


def body(**changed) -> bytes:
    message = {"id": ID, "kind": "cyclist", "lat": 43.6102, "lon": 3.8767, "heading": 270, "speed": 22, "count": 1,
               "age_ms": 800}
    message.update(changed)
    return json.dumps({k: v for k, v in message.items() if v is not ...}).encode()


def message(n: int = 0, **changed) -> dict:
    return r.parse_presence(body(id=ident(n), **changed), LIMITS, None)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def status_of(case: unittest.TestCase, call) -> r.Refused:
    with case.assertRaises(r.Refused) as caught:
        call()
    return caught.exception


class CellTest(unittest.TestCase):
    def test_formula(self):
        self.assertEqual(r.cell_of(43.6102, 3.8767), (1838, 1336))

    def test_edges(self):
        self.assertEqual(r.cell_of(0, 180)[0], 3599)
        self.assertEqual(r.cell_of(0, -180)[0], 0)
        self.assertEqual(r.cell_of(90, 0)[1], 1799)
        self.assertEqual(r.cell_of(-90, 0)[1], 0)

    def test_border_belongs_to_one_cell(self):
        self.assertEqual(r.cell_of(43.6, 3.9), (1839, 1336))
        for tenth in range(-1800, 1800):
            self.assertEqual(r.cell_of(0, tenth / 10)[0], tenth + 1800, tenth)
        for tenth in range(-900, 900):
            self.assertEqual(r.cell_of(tenth / 10, 0)[1], tenth + 900, tenth)


class ParseTest(unittest.TestCase):
    def refused(self, raw: bytes, status: int = 422, bbox=None) -> r.Refused:
        error = status_of(self, lambda: r.parse_presence(raw, LIMITS, bbox))
        self.assertEqual(error.status, status, error.reason)
        return error

    def test_good_message(self):
        self.assertEqual(r.parse_presence(body(), LIMITS, None),
                         {"id": ID, "kind": "cyclist", "lat": 43.6102, "lon": 3.8767, "heading": 270, "speed": 22,
                          "count": 1, "age_ms": 800})

    def test_defaults(self):
        got = r.parse_presence(body(heading=..., speed=..., count=..., age_ms=...), LIMITS, None)
        self.assertEqual(got, {"id": ID, "kind": "cyclist", "lat": 43.6102, "lon": 3.8767, "count": 1, "age_ms": 0})

    def test_rounds_to_four_decimals(self):
        got = r.parse_presence(body(lat=43.61024999, lon=3.87675001), LIMITS, None)
        self.assertEqual((got["lat"], got["lon"]), (43.6102, 3.8768))

    def test_no_minus_zero(self):
        got = r.parse_presence(body(lat=-0.00001, lon=-0.00001), LIMITS, None)
        self.assertEqual((str(got["lat"]), str(got["lon"])), ("0.0", "0.0"))

    def test_whole_floats_are_integers(self):
        self.assertEqual(r.parse_presence(body(speed=22.0), LIMITS, None)["speed"], 22)

    def test_unknown_member_422(self):
        self.refused(body(name="x"))

    def test_bad_numbers_422(self):
        for member in ("lat", "lon", "heading", "speed", "count", "age_ms"):
            for raw in ("NaN", "Infinity", "-Infinity", "true", '"12"', "null", "1e999", "[1]"):
                with self.subTest(member=member, raw=raw):
                    self.refused(json.dumps({**json.loads(body()), member: 0}).replace(
                        f'"{member}": 0', f'"{member}": {raw}').encode())
        for member in ("lat", "lon", "heading", "speed", "count", "age_ms"):
            for raw in ("1" + "0" * 350, "-1" + "0" * 350):
                with self.subTest(member=member, huge=raw[:2]):
                    self.refused(json.dumps({**json.loads(body()), member: 0}).replace(
                        f'"{member}": 0', f'"{member}": {raw}').encode())
        for member, value in (("speed", 12.5), ("lat", 91), ("lat", -91), ("lon", 181), ("lon", -181), ("count", 0),
                              ("count", 51), ("heading", 360), ("heading", -1), ("speed", 100), ("speed", -1),
                              ("age_ms", 10001), ("age_ms", -1)):
            with self.subTest(member=member, value=value):
                self.refused(body(**{member: value}))

    def test_bad_id_422(self):
        for bad in ("a" * 21, "a" * 65, "a" * 21 + " ", "a" * 21 + "/", 12, None, "é" * 22, "a" * 22 + "\n"):
            with self.subTest(bad=bad):
                self.refused(body(id=bad))
        self.refused(body(id=...))

    def test_bad_kind_422(self):
        self.refused(body(kind="car"))
        self.refused(body(kind=...))
        self.refused(body(kind=3))

    def test_missing_position_422(self):
        self.refused(body(lat=...))
        self.refused(body(lon=...))

    def test_not_json_422(self):
        for raw in (b"", b"{", b"\xff\xfe", b'{"id": "a", "id": "b"}'):
            with self.subTest(raw=raw):
                self.refused(raw)

    def test_not_object_422(self):
        for raw in (b"[]", b"3", b'"x"', b"null"):
            with self.subTest(raw=raw):
                self.refused(raw)

    def test_too_long_413(self):
        self.refused(b" " * 513, 413)
        self.assertEqual(r.parse_presence(body() + b" " * (512 - len(body())), LIMITS, None)["id"], ID)

    def test_outside_bbox_422(self):
        france = (-5.5, 41.0, 9.8, 51.2)
        self.assertEqual(r.parse_presence(body(), LIMITS, france)["id"], ID)
        self.refused(body(lat=52.0), bbox=france)
        self.refused(body(lon=10.0), bbox=france)

    def test_end_needs_only_id(self):
        self.assertEqual(r.parse_presence(json.dumps({"id": ID, "end": True}).encode(), LIMITS, (0, 0, 1, 1)),
                         {"id": ID, "end": True})
        self.refused(json.dumps({"id": ID, "end": "yes"}).encode())
        self.refused(json.dumps({"id": ID, "end": False}).encode())
        self.refused(json.dumps({"end": True}).encode())
        self.refused(json.dumps({"id": ID, "end": True, "lat": "junk"}).encode())
        self.refused(json.dumps({"id": ID, "end": True, "kind": "cyclist"}).encode())
        self.assertNotIn("end", r.parse_presence(body(end=False), LIMITS, None))

    def test_reason_never_echoes_input(self):
        for raw in (b'{"SECRET123": 1}', body(kind="SECRET123"), body(id="SECRET123"), b"SECRET123",
                    body(lat="SECRET123")):
            with self.subTest(raw=raw):
                self.assertNotIn("SECRET123", self.refused(raw).reason)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.shuffles = []
        self.store = self.make()

    def make(self, **limits):
        return r.Store(r.Limits(**limits), clock=self.clock, shuffle=self.shuffles.append)

    def put(self, n=0, address="a", store=None, **changed):
        (store or self.store).put(message(n, **changed), address)

    def refused(self, status, call):
        error = status_of(self, call)
        self.assertEqual(error.status, status, error.reason)

    def test_put_then_cell_has_no_id(self):
        self.put()
        self.assertEqual(self.store.cell(1838, 1336),
                         [{"kind": "cyclist", "lat": 43.6102, "lon": 3.8767, "heading": 270, "speed": 22, "count": 1,
                           "age": 0}])
        self.assertEqual(self.store.cell(1838, 1337), [])

    def test_optional_members_absent_when_not_given(self):
        self.put(heading=..., speed=...)
        self.assertEqual(self.store.cell(1838, 1336), [{"kind": "cyclist", "lat": 43.6102, "lon": 3.8767, "count": 1,
                                                        "age": 0}])

    def test_same_id_replaces_and_moves_cell(self):
        self.put()
        self.clock.now += 3
        self.put(lon=3.9001)
        self.assertEqual(self.store.cell(1838, 1336), [])
        self.assertEqual([p["lon"] for p in self.store.cell(1839, 1336)], [3.9001])
        self.assertEqual(self.store.sweep(), 1)

    def test_expires_after_ttl(self):
        self.put(age_ms=0)
        self.clock.now += 29
        self.assertEqual(len(self.store.cell(1838, 1336)), 1)
        self.clock.now += 2
        self.assertEqual(self.store.cell(1838, 1336), [])
        self.assertEqual(self.store.sweep(), 0)

    def test_life_counts_from_the_fix(self):
        self.put(age_ms=10000)
        self.clock.now += 19
        self.assertEqual(self.store.cell(1838, 1336)[0]["age"], 29)
        self.clock.now += 1.5
        self.assertEqual(self.store.cell(1838, 1336), [])
        self.assertEqual(self.store.sweep(), 0)

    def test_age_adds_fix_age(self):
        self.put(age_ms=4000)
        self.clock.now += 3.2
        self.assertEqual(self.store.cell(1838, 1336)[0]["age"], 7)

    def test_too_soon_429(self):
        self.put()
        self.clock.now += 1.9
        self.refused(429, self.put)
        self.clock.now += 0.1
        self.put()

    def test_id_life_410(self):
        for _ in range(200):
            self.put()
            self.clock.now += 3
        self.refused(410, self.put)
        self.clock.now += 3
        self.refused(410, self.put)
        self.clock.now += 120
        self.refused(410, self.put)      # the retired id is not accepted again once its presence is gone
        self.put(1)

    def test_end_removes(self):
        self.put()
        self.store.put({"id": ident(0), "end": True}, "a")
        self.assertEqual(self.store.cell(1838, 1336), [])
        self.assertEqual(self.store.sweep(), 0)

    def test_an_id_is_not_accepted_again_after_a_pause(self):
        self.put()
        self.clock.now += 31
        self.refused(410, self.put)
        self.clock.now += 500
        self.refused(410, self.put)
        self.clock.now += 200
        self.put()                           # forgotten ten minutes after it was last refused or dropped

    def test_an_id_is_not_accepted_again_after_end(self):
        self.put()
        self.store.put({"id": ident(0), "end": True}, "a")
        self.clock.now += 3
        self.refused(410, self.put)

    def test_too_many_retired_ids_503(self):
        store = self.make(max_presences=2, ids_per_address=0)
        for n in range(8):
            self.put(n, store=store)
            store.put({"id": ident(n), "end": True}, "a")
        self.refused(503, lambda: self.put(8, store=store))
        self.clock.now += 601
        self.put(8, store=store)

    def test_full_store_is_not_swept_at_every_refusal(self):
        store = self.make(max_presences=2)
        self.put(0, store=store)
        self.put(1, store=store)
        swept = []
        inner = store._sweep
        store._sweep = lambda now: swept.append(now) or inner(now)
        for n in range(2, 12):
            self.refused(503, lambda: self.put(n, store=store))
        self.assertLessEqual(len(swept), 1)

    def test_end_of_unknown_id_is_ok(self):
        self.store.put({"id": ident(7), "end": True}, "a")
        self.assertEqual(self.store.sweep(), 0)

    def test_full_store_503_but_known_ids_continue(self):
        store = self.make(max_presences=3)
        for n in range(3):
            self.put(n, store=store)
        self.refused(503, lambda: self.put(3, store=store))
        self.clock.now += 3
        self.put(1, store=store)
        self.clock.now += 28                 # 0 and 2 expire, 1 lives (fix ages are 0.8 s)
        self.put(3, store=store)
        self.assertEqual(store.sweep(), 2)

    def test_ids_per_address_429(self):
        store = self.make(ids_per_address=2)
        self.put(0, store=store)
        self.put(1, store=store)
        self.refused(429, lambda: self.put(2, store=store))
        self.put(2, address="b", store=store)

    def test_posts_per_minute_429(self):
        store = self.make(posts_per_minute=3, min_interval_s=0)
        for _ in range(3):
            self.put(store=store)
            self.clock.now += 1
        self.refused(429, lambda: self.put(store=store))
        self.put(address="b", n=1, store=store)
        self.clock.now += 60
        self.put(2, store=store)             # a new id: the first one ended with its presence

    def test_limits_zero_disable(self):
        store = self.make(ids_per_address=0, posts_per_minute=0)
        for n in range(700):
            self.put(n, store=store)
        self.assertEqual(store.sweep(), 700)

    def test_cell_is_shuffled(self):
        self.put(0)
        self.put(1)
        got = self.store.cell(1838, 1336)
        self.assertEqual(len(self.shuffles), 1)
        self.assertIs(self.shuffles[0], got)

    def test_sweep_forgets_addresses_too(self):
        store = self.make(ids_per_address=1)
        self.put(0, store=store)
        self.clock.now += 31
        store.sweep()
        self.put(1, store=store)
        self.assertEqual(store.sweep(), 1)


ENV = {"PRESENCE_OPERATOR_NAME": "Example", "PRESENCE_OPERATOR_CONTACT": "relay@example.org", "PRESENCE_PORT": "0"}
KEY = "k-7f3a9c1e5b2d4f60a8c1"


def schema_problems(doc, name):
    schema = json.loads((ROOT / "schema" / f"presence-{name}.schema.json").read_text(encoding="utf-8"))
    return cd.conforms(doc, schema, schema)


class ConfigTest(unittest.TestCase):
    def test_defaults(self):
        config = r.Config.from_env({k: v for k, v in ENV.items() if k != "PRESENCE_PORT"})
        self.assertEqual((config.host, config.port, config.prefix), ("127.0.0.1", 8086, "/presence/v0/"))
        self.assertEqual((config.bbox, config.countries, config.keys, config.trust_forwarded),
                         (None, (), frozenset(), False))
        self.assertEqual(config.limits, r.Limits())
        self.assertEqual(config.limits.ids_per_address, 200)

    def test_settings(self):
        config = r.Config.from_env({**ENV, "PRESENCE_BBOX": "-5.5,41,9.8,51.2", "PRESENCE_COUNTRIES": "FR, BE",
                                    "PRESENCE_TRUST_FORWARDED": "on", "PRESENCE_PREFIX": "/p/v0",
                                    "PRESENCE_IDS_PER_ADDRESS": "0", "PRESENCE_POSTS_PER_MINUTE": "7",
                                    "PRESENCE_MAX_PRESENCES": "9", "PRESENCE_HOST": "0.0.0.0"})
        self.assertEqual((config.bbox, config.countries, config.trust_forwarded, config.prefix, config.host),
                         ((-5.5, 41.0, 9.8, 51.2), ("FR", "BE"), True, "/p/v0/", "0.0.0.0"))
        self.assertEqual((config.limits.ids_per_address, config.limits.posts_per_minute, config.limits.max_presences),
                         (0, 7, 9))

    def test_missing_operator_names_the_variable(self):
        for name in ("PRESENCE_OPERATOR_NAME", "PRESENCE_OPERATOR_CONTACT"):
            with self.assertRaises(ValueError) as caught:
                r.Config.from_env({k: v for k, v in ENV.items() if k != name})
            self.assertIn(name, str(caught.exception))

    def test_bad_values_do_not_echo(self):
        for name, value in (("PRESENCE_BBOX", "SECRET123"), ("PRESENCE_BBOX", "9,41,-5,51"), ("PRESENCE_BBOX", "1,2,3"),
                            ("PRESENCE_PORT", "SECRET123"), ("PRESENCE_TRUST_FORWARDED", "SECRET123"),
                            ("PRESENCE_COUNTRIES", "SECRET123"), ("PRESENCE_PREFIX", "SECRET123"),
                            ("PRESENCE_POSTS_PER_MINUTE", "-1"), ("PRESENCE_KEYS_FILE", "/nowhere/SECRET123")):
            with self.subTest(name=name, value=value):
                with self.assertRaises(ValueError) as caught:
                    r.Config.from_env({**ENV, name: value})
                self.assertIn(name, str(caught.exception))
                self.assertNotIn("SECRET123", str(caught.exception))

    def test_keys_file_comments_and_blank_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "keys"
            path.write_text(f"# the bike app\n\n{KEY}\n  other-key-0123456789  \n", encoding="utf-8")
            config = r.Config.from_env({**ENV, "PRESENCE_KEYS_FILE": str(path)})
            self.assertEqual(config.keys, frozenset({KEY, "other-key-0123456789"}))
            path.write_text("short\n", encoding="utf-8")
            with self.assertRaises(ValueError) as caught:
                r.Config.from_env({**ENV, "PRESENCE_KEYS_FILE": str(path)})
            self.assertNotIn("short", str(caught.exception))


class HttpTest(unittest.TestCase):
    def start(self, timeout=10.0, max_connections=512, **env):
        self.config = r.Config.from_env({**ENV, **env})
        self.store = r.Store(self.config.limits)
        self.server = r.make_server(self.config, self.store, request_timeout=timeout,
                                    max_connections=max_connections)
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def setUp(self):
        self.written = io.StringIO()
        for redirect in (contextlib.redirect_stdout, contextlib.redirect_stderr):
            context = redirect(self.written)
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        self.start()

    def ask(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.request(method, self.config.prefix + path if not path.startswith("/") else path, body=body,
                               headers=headers or {})
            answer = connection.getresponse()
            raw = answer.read()
            return answer.status, dict(answer.getheaders()), (json.loads(raw) if raw else None)
        finally:
            connection.close()

    def post(self, n=0, headers=None, **changed):
        return self.ask("POST", "presence", body(id=ident(n), **changed), headers)[0]

    def test_index_conforms_to_schema(self):
        status, headers, doc = self.ask("GET", "index.json")
        self.assertEqual(status, 200)
        self.assertEqual(schema_problems(doc, "index"), [])
        self.assertEqual((doc["write"], doc["operator"], doc["ttl"], doc["coverage"]),
                         ("open", {"name": "Example", "contact": "relay@example.org"}, 30, {}))
        self.assertEqual(doc["limits"], {"max_fix_age_ms": 10000, "min_interval_s": 2.0, "id_life_s": 600,
                                         "max_body_bytes": 512})
        self.assertIn("No alert does not mean that the road is clear", doc["disclaimer"])

    def test_index_gives_the_coverage(self):
        self.start(PRESENCE_BBOX="-5.5,41,9.8,51.2", PRESENCE_COUNTRIES="FR")
        doc = self.ask("GET", "index.json")[2]
        self.assertEqual(doc["coverage"], {"countries": ["FR"], "bbox": [-5.5, 41.0, 9.8, 51.2]})
        self.assertEqual(schema_problems(doc, "index"), [])
        self.assertEqual(self.post(lat=60.0), 422)
        self.assertEqual(self.ask("GET", "cells/1838/1500.json")[2]["presences"], [])

    def test_post_then_read_cell(self):
        self.assertEqual(self.ask("POST", "presence", body()), (204, unittest.mock.ANY, None))
        status, _headers, doc = self.ask("GET", "cells/1838/1336.json")
        self.assertEqual(status, 200)
        self.assertEqual(schema_problems(doc, "cell"), [])
        self.assertEqual((doc["format"], doc["version"], doc["ttl"]), ("road-presence-exchange", "0.1", 30))
        self.assertEqual(doc["presences"], [{"kind": "cyclist", "lat": 43.6102, "lon": 3.8767, "heading": 270,
                                             "speed": 22, "count": 1, "age": 0}])
        self.assertEqual(self.ask("POST", "presence", json.dumps({"id": ID, "end": True}))[0], 204)
        self.assertEqual(self.ask("GET", "cells/1838/1336.json")[2]["presences"], [])

    def test_headers_of_get(self):
        for path in ("index.json", "cells/0/0.json"):
            headers = self.ask("GET", path)[1]
            self.assertEqual((headers["Cache-Control"], headers["Access-Control-Allow-Origin"], headers["Content-Type"]),
                             ("public, max-age=2", "*", "application/json; charset=utf-8"))
        status, headers, doc = self.ask("HEAD", "index.json")
        self.assertEqual((status, doc), (200, None))
        self.assertGreater(int(headers["Content-Length"]), 100)
        status, headers, _doc = self.ask("OPTIONS", "presence")
        self.assertEqual(status, 204)
        self.assertEqual((headers["Access-Control-Allow-Origin"], headers["Access-Control-Allow-Methods"],
                          headers["Access-Control-Allow-Headers"]), ("*", "GET, POST", "Authorization, Content-Type"))

    def test_refusal_bodies(self):
        self.assertEqual(self.ask("POST", "presence", body(kind="car")), (422, unittest.mock.ANY,
                                                                          {"error": "kind is missing or not known"}))
        self.assertEqual(self.post(), 204)
        self.assertEqual(self.post(), 429)

    def test_statuses(self):
        for method, path, status in (("GET", "index.json?x=1", 404), ("GET", "cells/1/1.json?", 404),
                                     ("GET", "nothing", 404), ("GET", "/", 404), ("GET", "/index.json", 404),
                                     ("GET", "cells/a/b.json", 404), ("GET", "cells/3600/0.json", 404),
                                     ("GET", "cells/0/1800.json", 404), ("GET", "cells/-1/0.json", 404),
                                     ("GET", "cells/1/1", 404), ("GET", "cells/00001/1.json", 404),
                                     ("GET", "cells/1/../../index.json", 404), ("GET", "../index.json", 404),
                                     ("GET", "presence", 405), ("PUT", "presence", 405), ("DELETE", "presence", 405),
                                     ("PATCH", "index.json", 405), ("POST", "index.json", 405),
                                     ("POST", "presence?x=1", 404)):
            with self.subTest(method=method, path=path):
                self.assertEqual(self.ask(method, path, b"{}" if method != "GET" else None)[0], status)

    def raw(self, request: bytes, close_write=True) -> bytes:
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall(request)
            if close_write:
                sock.shutdown(socket.SHUT_WR)
            chunks = []
            while chunk := sock.recv(4096):
                chunks.append(chunk)
            return b"".join(chunks)

    def test_bodies(self):
        path = self.config.prefix.encode() + b"presence"
        head = b"POST " + path + b" HTTP/1.1\r\nHost: x\r\n"
        self.assertIn(b" 411 ", self.raw(head + b"\r\n" + body()).split(b"\r\n")[0])
        self.assertIn(b" 411 ", self.raw(head + b"Content-Length: abc\r\n\r\n").split(b"\r\n")[0])
        self.assertIn(b" 411 ", self.raw(head + b"Content-Length: -5\r\n\r\n").split(b"\r\n")[0])
        self.assertIn(b" 413 ", self.raw(head + b"Content-Length: 600\r\n\r\n" + b" " * 600).split(b"\r\n")[0])
        self.assertIn(b" 400 ", self.raw(head + b"Content-Length: 100\r\n\r\n{").split(b"\r\n")[0])
        self.assertEqual(self.store.sweep(), 0)

    def test_huge_content_length_413(self):
        path = self.config.prefix.encode() + b"presence"
        first = self.raw(b"POST " + path + b" HTTP/1.1\r\nContent-Length: " + b"9" * 5000 + b"\r\n\r\n")
        self.assertIn(b" 413 ", first.split(b"\r\n")[0])
        self.assertEqual(self.written.getvalue(), "")

    def test_huge_number_422_and_nothing_written(self):
        raw = body().replace(b'"lat": 43.6102', b'"lat": 1' + b"0" * 350)
        self.assertEqual(self.ask("POST", "presence", raw)[0], 422)
        self.assertEqual(self.written.getvalue(), "")

    def test_dripping_sender_is_dropped_at_the_deadline(self):
        self.start(timeout=0.6)
        path = self.config.prefix.encode() + b"presence"
        for request in (b"POST " + path + b" HTTP/1.1\r\nContent-Length: 400\r\n\r\n", b"GET " + path,
                        b"POST " + path + b" HTTP/1.1\r\nContent-Length: 60000\r\n\r\n"):
            with self.subTest(request=request[:40]):
                started = time.monotonic()
                with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
                    sock.sendall(request)
                    try:
                        while time.monotonic() - started < 5:
                            sock.sendall(b" ")
                            time.sleep(0.15)
                    except OSError:
                        pass
                self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(self.ask("GET", "index.json")[0], 200)
        self.assertEqual(self.written.getvalue(), "")

    def test_connections_are_capped(self):
        self.start(timeout=1.0, max_connections=4)
        idle = [socket.create_connection(("127.0.0.1", self.port), timeout=5) for _ in range(4)]
        self.addCleanup(lambda: [sock.close() for sock in idle])
        time.sleep(0.2)
        with self.assertRaises((http.client.HTTPException, OSError)):
            self.ask("GET", "index.json")
        time.sleep(2.2)                      # the idle ones are dropped at their deadline
        self.assertEqual(self.ask("GET", "index.json")[0], 200)

    def test_port_in_use_says_so(self):
        with self.assertRaises(OSError):
            r.make_server(r.Config.from_env({**ENV, "PRESENCE_PORT": str(self.port)}), self.store)

    def test_bearer_scheme_in_any_case(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "keys"
            path.write_text(KEY + "\n", encoding="utf-8")
            self.start(PRESENCE_KEYS_FILE=str(path))
        self.assertEqual(self.post(headers={"Authorization": "bearer " + KEY}), 204)

    def test_stalled_sender_is_dropped(self):
        self.start(timeout=0.3)
        path = self.config.prefix.encode() + b"presence"
        started = time.monotonic()
        self.raw(b"POST " + path + b" HTTP/1.1\r\nHost: x\r\nContent-Length: 100\r\n\r\n{", close_write=False)
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(self.ask("GET", "index.json")[0], 200)

    def test_key_required(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "keys"
            path.write_text(KEY + "\n", encoding="utf-8")
            self.start(PRESENCE_KEYS_FILE=str(path))
        self.assertEqual(self.post(), 401)
        self.assertEqual(self.post(headers={"Authorization": "Bearer wrong-key-0123456789"}), 401)
        self.assertEqual(self.post(headers={"Authorization": KEY}), 401)
        self.assertEqual(self.post(headers={"Authorization": "Bearer " + KEY}), 204)
        self.assertEqual(self.ask("GET", "index.json")[2]["write"], "key")
        self.assertEqual(len(self.ask("GET", "cells/1838/1336.json")[2]["presences"]), 1)

    def test_forwarded_ignored_unless_trusted(self):
        self.start(PRESENCE_IDS_PER_ADDRESS="1")
        self.assertEqual(self.post(0, headers={"X-Forwarded-For": "192.0.2.1"}), 204)
        self.assertEqual(self.post(1, headers={"X-Forwarded-For": "192.0.2.2"}), 429)
        self.start(PRESENCE_IDS_PER_ADDRESS="1", PRESENCE_TRUST_FORWARDED="on")
        self.assertEqual(self.post(0, headers={"X-Forwarded-For": "192.0.2.1"}), 204)
        self.assertEqual(self.post(1, headers={"X-Forwarded-For": "192.0.2.2, 198.51.100.7"}), 204)
        self.assertEqual(self.post(2, headers={"X-Forwarded-For": " 192.0.2.2"}), 429)
        self.assertEqual(self.post(3), 204)

    def test_nothing_identifying_is_written(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "keys"
            path.write_text(KEY + "\n", encoding="utf-8")
            self.start(PRESENCE_KEYS_FILE=str(path), PRESENCE_TRUST_FORWARDED="on")
        good = {"Authorization": "Bearer " + KEY, "X-Forwarded-For": "192.0.2.77"}
        self.assertEqual(self.post(headers=good), 204)
        self.assertEqual(self.post(headers=good), 429)
        self.assertEqual(self.post(headers={"Authorization": "Bearer nope-" + KEY}), 401)
        self.assertEqual(self.post(1, headers=good, lat="43.6102"), 422)
        self.ask("GET", "cells/1838/1336.json")
        self.ask("GET", "cells/1838/1336.json?" + ident(0))
        self.ask("BREW", "presence", body())
        self.raw(b"GARBAGE " + ident(0).encode() + b"\r\n\r\n")
        self.raw(b"POST " + self.config.prefix.encode() + b"presence HTTP/1.1\r\nContent-Length: 100\r\n\r\n" + body()[:50])
        written = self.written.getvalue()
        for secret in (ident(0), ident(1), "43.61", "3.87", KEY, "192.0.2.77", "127.0.0.1", "1838", "1336"):
            with self.subTest(secret=secret):
                self.assertNotIn(secret, written)

    def test_a_failing_request_writes_one_fixed_line(self):
        self.store.cell = lambda x, y: 1 / 0
        self.assertEqual(self.ask("GET", "cells/1838/1336.json")[::2], (500, {"error": "the relay failed"}))
        self.assertEqual(self.written.getvalue(), "relay: a request failed (ZeroDivisionError)\n")

    def test_many_threads(self):
        self.start(PRESENCE_IDS_PER_ADDRESS="0", PRESENCE_POSTS_PER_MINUTE="0")
        self.store.limits = r.Limits(min_interval_s=0, ids_per_address=0, posts_per_minute=0)
        failures = []
        until = time.monotonic() + 2

        def one(n):
            try:
                while time.monotonic() < until:
                    if self.post(n, lon=3.80 + (n % 5) / 10) != 204:
                        failures.append("post")
                    for x in (1838, 1839):
                        status, _h, doc = self.ask("GET", f"cells/{x}/1336.json")
                        if status != 200 or schema_problems(doc, "cell"):
                            failures.append("get")
            except Exception as error:      # noqa: BLE001
                failures.append(type(error).__name__)

        threads = [threading.Thread(target=one, args=(n,)) for n in range(50)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(failures, [])
        self.assertEqual(self.store.sweep(), 50)
        total = sum(len(self.ask("GET", f"cells/{x}/1336.json")[2]["presences"]) for x in range(1837, 1844))
        self.assertEqual(total, 50)


if __name__ == "__main__":
    unittest.main()
