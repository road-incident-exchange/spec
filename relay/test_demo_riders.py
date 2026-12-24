"""Tests of the demo riders. Run: python3 -m unittest discover -s relay"""

import contextlib
import io
import json
import math
import threading
import unittest
from pathlib import Path

import demo_riders as d
import relay as r

ROOT = Path(__file__).resolve().parent.parent
A, B = (43.60, 3.80), (43.70, 3.95)


def metres(a, b):
    north = (b[0] - a[0]) * 111_320
    east = (b[1] - a[1]) * 111_320 * math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot(north, east)


class RiderTest(unittest.TestCase):
    def test_silent_for_the_first_500_m_and_a_random_stretch_more(self):
        silences = set()
        for _ in range(30):
            rider = d.Rider(A, B, 22)
            silences.add(round(rider.silent_m))
            self.assertTrue(500 <= rider.silent_m <= 1000)
            self.assertIsNone(rider.message(0))
            self.assertIsNone(rider.message(81))            # 495 m
            self.assertIsNotNone(rider.message(165))        # 1008 m
        self.assertGreater(len(silences), 10)

    def test_the_abandoned_id_is_withdrawn(self):
        rider = d.Rider(A, B, 22)
        first = rider.message(400)["id"]
        self.assertEqual(rider.withdrawn(), [])
        second = rider.message(600)["id"]
        self.assertNotEqual(first, second)
        self.assertEqual(rider.withdrawn(), [first])
        self.assertEqual(rider.withdrawn(), [])

    def test_moves_along_the_line_at_speed(self):
        rider = d.Rider(A, B, 22)
        first, second = rider.message(200), rider.message(260)
        ridden = metres((first["lat"], first["lon"]), (second["lat"], second["lon"]))
        self.assertAlmostEqual(ridden, 22 / 3.6 * 60, delta=15)      # positions are rounded to about 10 m
        self.assertAlmostEqual(metres(A, (first["lat"], first["lon"])), 22 / 3.6 * 200, delta=15)

    def test_offset_spreads_riders_without_shortening_the_silence(self):
        rider = d.Rider(A, B, 22, offset_m=3000)
        self.assertIsNone(rider.message(60))
        message = rider.message(200)
        self.assertAlmostEqual(metres(A, (message["lat"], message["lon"])), 3000 + 22 / 3.6 * 200, delta=15)

    def test_turns_back_at_the_end(self):
        length = metres(A, B)
        rider = d.Rider(A, B, 36, offset_m=length - 1000)            # 10 m/s
        rider.silent_m = 500
        out, back = rider.message(60), rider.message(200)            # 400 m before the end, 1000 m after it
        self.assertAlmostEqual(metres(B, (out["lat"], out["lon"])), 400, delta=15)
        self.assertAlmostEqual(metres(B, (back["lat"], back["lon"])), 1000, delta=15)
        self.assertEqual(abs(out["heading"] - back["heading"]), 180)

    def test_new_id_within_ten_minutes(self):
        rider = d.Rider(A, B, 22)
        ids = [rider.message(t)["id"] for t in range(200, 2000, 4)]
        changes = [i for i in range(1, len(ids)) if ids[i] != ids[i - 1]]
        self.assertGreaterEqual(len(changes), 3)
        self.assertLess(max(b - a for a, b in zip([0] + changes, changes)) * 4, 600)
        self.assertEqual(len(set(ids)), len(changes) + 1)

    def test_messages_are_accepted_by_the_relay_rules(self):
        rider = d.Rider(A, B, 22, kind="horse_rider")
        message = rider.message(200)
        parsed = r.parse_presence(json.dumps(message).encode(), r.Limits(), None)
        self.assertEqual({k: parsed[k] for k in message}, message)
        self.assertEqual((message["kind"], message["speed"]), ("horse_rider", 22))
        self.assertTrue(40 <= message["heading"] <= 50, message["heading"])


class RunTest(unittest.TestCase):
    def setUp(self):
        config = r.Config.from_env({"PRESENCE_OPERATOR_NAME": "Example", "PRESENCE_OPERATOR_CONTACT": "x@example.org",
                                    "PRESENCE_PORT": "0"})
        self.store = r.Store(r.Limits(min_interval_s=0))
        self.server = r.make_server(config, self.store)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/presence/v0/"

    def run_demo(self, *more):
        now = [0.0]
        alive = []

        def sleep(seconds):
            alive.append(self.store.sweep())
            now[0] += seconds

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = d.main(["--relay", self.url, "--from", "43.60,3.80", "--to", "43.70,3.95", "--riders", "5",
                             "--seconds", "300", *more], clock=lambda: now[0], sleep=sleep)
        return status, alive, out.getvalue()

    def test_run_against_a_local_relay(self):
        status, alive, printed = self.run_demo()
        self.assertEqual(status, 0)
        self.assertEqual(alive[0], 0)                   # silent at the start
        self.assertEqual(max(alive), 5)
        self.assertEqual(self.store.sweep(), 0)         # withdrawn at the end
        self.assertRegex(printed, r"demo: 5 riders, \d+ messages accepted, 0 refused")
        self.assertNotIn("43.6", printed)

    def test_a_dead_relay_is_counted_not_fatal(self):
        self.url = "http://127.0.0.1:9/presence/v0/"
        status, _alive, printed = self.run_demo()
        self.assertEqual(status, 1)
        self.assertRegex(printed, r"demo: 5 riders, 0 messages accepted, \d+ refused")

    def test_bad_arguments(self):
        for bad in (["--from", "x"], ["--relay", "ftp://example.org/"], ["--riders", "0"], ["--speed", "0"],
                    ["--speed", "7"], ["--speed", "100"], ["--to", "43.60,3.80"]):
            with self.subTest(bad=bad), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    d.main(["--relay", self.url, "--from", "43.60,3.80", "--to", "43.70,3.95", *bad])


if __name__ == "__main__":
    unittest.main()
