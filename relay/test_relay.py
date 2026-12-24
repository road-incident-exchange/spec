"""Tests of the reference relay. Run: python3 -m unittest discover -s relay"""

import json
import unittest

import relay as r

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
        self.put()
        self.clock.now += 29
        self.assertEqual(len(self.store.cell(1838, 1336)), 1)
        self.clock.now += 2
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
        self.clock.now += 28                 # 0 and 2 expire, 1 lives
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
        self.put(store=store)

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


if __name__ == "__main__":
    unittest.main()
