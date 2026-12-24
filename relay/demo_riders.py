#!/usr/bin/env python3
"""Invented riders for trying a relay of Road Presence Exchange 0.1 (draft). See ../PRESENCE.md.

They ride to and fro along a straight line you give and post their presence every 4 seconds. Nothing here
is real: use it on a relay of your own, never on someone else's. The riders follow section 5 of the document as
far as it applies to them: silent for the first 500 m and a random stretch more, a new id well within 10 minutes,
the abandoned id withdrawn, everything withdrawn at the end. They never stop and have no home, so the rules about
stops and private zones do not show here.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import secrets
import sys
import time
import urllib.error
import urllib.request

EVERY_S = 4
SILENT_M = (500, 1000)   # each rider stays silent for a distance drawn in this range
ID_LIFE_S = 540          # under the 10 minutes a relay allows
DEGREE_M = 111_320


class Rider:
    """One invented rider on the line from `start` to `end` (lat, lon), turning back at each end."""

    def __init__(self, start: tuple[float, float], end: tuple[float, float], km_h: float, kind: str = "cyclist",
                 offset_m: float = 0.0):
        self.start, self.end, self.km_h, self.kind, self.offset_m = start, end, km_h, kind, offset_m
        north = (end[0] - start[0]) * DEGREE_M
        east = (end[1] - start[1]) * DEGREE_M * math.cos(math.radians((start[0] + end[0]) / 2))
        self.length_m = math.hypot(north, east)
        self.heading = round(math.degrees(math.atan2(east, north))) % 360
        self.silent_m = random.uniform(*SILENT_M)
        self._epoch = None
        self._withdrawn: list[str] = []
        self.id = None

    def withdrawn(self) -> list[str]:
        """The ids abandoned since the last call: each is to be withdrawn from the relay with `end`."""
        out, self._withdrawn = self._withdrawn, []
        return out

    def message(self, t: float) -> dict | None:
        """The presence to post `t` seconds after setting off, or None while the rider must stay silent."""
        ridden = self.km_h / 3.6 * t
        if ridden < self.silent_m:
            return None
        if int(t // ID_LIFE_S) != self._epoch:
            if self.id is not None:
                self._withdrawn.append(self.id)
            self._epoch, self.id = int(t // ID_LIFE_S), secrets.token_urlsafe(16)
        along = (self.offset_m + ridden) % (2 * self.length_m)
        back = along > self.length_m
        share = (2 * self.length_m - along if back else along) / self.length_m
        return {"id": self.id, "kind": self.kind,
                "lat": round(self.start[0] + (self.end[0] - self.start[0]) * share, 4),
                "lon": round(self.start[1] + (self.end[1] - self.start[1]) * share, 4),
                "heading": (self.heading + 180) % 360 if back else self.heading, "speed": round(self.km_h)}


def post(url: str, message: dict, key: str | None) -> bool:
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    request = urllib.request.Request(url + "presence", json.dumps(message).encode(), headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.status == 204
    except (urllib.error.URLError, OSError):
        return False


def _point(text: str) -> tuple[float, float]:
    try:
        lat, lon = (float(part) for part in text.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError("give LAT,LON in degrees") from None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise argparse.ArgumentTypeError("give LAT,LON in degrees")
    return lat, lon


def _relay(text: str) -> str:
    if not text.startswith(("http://", "https://")) or "?" in text:
        raise argparse.ArgumentTypeError("give the folder of the relay, such as http://127.0.0.1:8086/presence/v0/")
    return text if text.endswith("/") else text + "/"


def _within(kind, low, high):
    def parse(text: str):
        try:
            value = kind(text)
        except ValueError:
            value = None
        if value is None or not low <= value <= high:
            raise argparse.ArgumentTypeError(f"give a number from {low} to {high}")
        return value
    return parse


def main(argv=None, *, clock=time.monotonic, sleep=time.sleep) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--relay", required=True, type=_relay, help="folder of the relay")
    parser.add_argument("--from", dest="start", required=True, type=_point, metavar="LAT,LON")
    parser.add_argument("--to", dest="end", required=True, type=_point, metavar="LAT,LON")
    parser.add_argument("--riders", type=_within(int, 1, 1000), default=20)
    parser.add_argument("--speed", type=_within(float, 8, 99), default=22,
                        help="km/h, from 8 (below, a sender stays silent) to 99")
    parser.add_argument("--seconds", type=_within(float, 1, 86400), default=300, help="how long to ride")
    parser.add_argument("--key", help="write key, when the relay asks for one")
    args = parser.parse_args(argv)
    if args.start == args.end:
        parser.error("--from and --to must be two different places")
    riders = [Rider(args.start, args.end, args.speed) for _ in range(args.riders)]
    for n, rider in enumerate(riders):
        rider.offset_m = 2 * rider.length_m * n / len(riders)
    accepted = refused = 0

    def report():
        print(f"demo: {len(riders)} riders, {accepted} messages accepted, {refused} refused", flush=True)

    began = clock()
    reported = 0
    try:
        while (t := clock() - began) < args.seconds:
            for rider in riders:
                message = rider.message(t)
                for old in rider.withdrawn():
                    post(args.relay, {"id": old, "end": True}, args.key)
                if message is not None:
                    if post(args.relay, message, args.key):
                        accepted += 1
                    else:
                        refused += 1
            if t - reported >= 60:
                reported = t
                report()
            sleep(EVERY_S)
    except KeyboardInterrupt:
        pass
    for rider in riders:
        if rider.id is not None:
            post(args.relay, {"id": rider.id, "end": True}, args.key)
    report()
    return 0 if accepted else 1


if __name__ == "__main__":
    sys.exit(main())
