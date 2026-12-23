"""Tests of check_directory.py. Run: python3 -m unittest discover -s tools"""

import contextlib
import copy
import io
import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import check_directory as cd

EXAMPLES = cd.ROOT / "examples"
URL = "https://feeds.example.org/open/v1/"
HOME = "https://feeds.example.org"


def example(name):
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def entry(**more):
    index = example("index.json")
    return {"url": URL, "publisher": {"name": index["publisher"]["name"]}, "coverage": index["coverage"], **more}


def directory(*feeds):
    return {"format": "road-incident-exchange-directory", "version": "1.0", "generated": "2026-12-23T08:00:00Z",
            "feeds": list(feeds)}


def site(**changed):
    """The files of a good feed by address; `changed` replaces some by a short name (None: missing)."""
    files = {"well_known": (HOME + cd.WELL_KNOWN, directory(entry())), "index": (URL + "index.json", example("index.json")),
             "changes": (URL + "changes.json", example("changes.json")),
             "incidents": (URL + "incidents.geojson", example("incidents.geojson"))}
    pages = {url: changed.get(name, doc) for name, (url, doc) in files.items()}

    def get(url):
        if pages[url] is None:
            raise cd.Refused("answers HTTP 404")
        return pages[url] if isinstance(pages[url], bytes) else json.dumps(pages[url]).encode()
    return get


def problems(listed=None, **changed):
    return cd.feed_problems(listed or entry(), site(**changed))[0]


class DirectoryTest(unittest.TestCase):

    def test_the_directory_of_this_repository_and_the_example_are_good(self):
        self.assertEqual(cd.directory_problems(cd.parsed((cd.ROOT / "directory.json").read_bytes())), [])
        self.assertEqual(cd.directory_problems(example("directory.json")), [])

    def test_the_entry_shown_in_the_guide_is_good(self):
        text = (cd.ROOT / "DIRECTORY.md").read_text(encoding="utf-8")
        shown = json.loads(text.split("```json\n")[1].split("```")[0])
        self.assertEqual(cd.directory_problems(directory(shown)), [])

    def test_addresses(self):
        self.assertIsNone(cd.url_problem(URL))
        for url in ("http://example.org/v1/", "https://example.org/v1", "https://u:p@example.org/", "https://@example.org/",
                    "https://example.org:8443/", "https://example.org/?a=/", "https://example.org/#/", "https:///v1/",
                    "https://localhost/", "https://127.0.0.1/", "https://[::1]/", "https://Example.org/", "https://2130706433/",
                    "https://example.org/a/../b/", "https://example.org/a b/", "https://exämple.org/", "https://example.org\\@x/",
                    "https://example.org/v1/\n", "https://example.org:x/", "https://[/"):
            self.assertIsNotNone(cd.url_problem(url), url)

    def test_entries_that_are_refused(self):
        for feeds in ([entry(), entry()], [entry(publisher={"name": " "})], [entry(coverage={"countries": []})],
                      [entry(coverage={"countries": ["FR", "FR"]})], [entry(coverage={"countries": ["FR"], "bbox": [9, 41, -5, 51]})],
                      [entry(publisher={"name": "A", "url": "javascript:alert(1)"})], ["x"], [{"url": URL}]):
            self.assertNotEqual(cd.directory_problems(directory(*feeds)), [], feeds)
        for document in ([], None, {}, dict(directory(), format="other"), dict(directory(), feeds={})):
            self.assertNotEqual(cd.directory_problems(document), [], document)

    def test_json_that_is_refused(self):
        for body in (b"{", b'{"a":1,"a":2}', b'{"a":NaN}', b"\xff", b"[" * 200000):
            with self.assertRaises(cd.Refused):
                cd.parsed(body)

    def test_only_new_and_changed_entries_are_read(self):
        old, new = entry(), entry(url="https://other.example.org/v1/")
        self.assertEqual(cd.to_read(directory(old, new), directory(old)), [new])
        moved = entry(coverage={"countries": ["FR"]})
        self.assertEqual(cd.to_read(directory(moved), directory(old)), [moved])
        self.assertEqual(cd.to_read(directory(old, new), None), [old, new])


class FeedTest(unittest.TestCase):

    def test_the_examples_make_a_good_feed(self):
        found, notes = cd.feed_problems(entry(), site())
        self.assertEqual(found, [])
        self.assertIn("source rrn (official): licence Licence Ouverte 2.0", notes)
        self.assertTrue(any(n.endswith(" incidents") for n in notes), notes)

    def test_every_file_is_needed(self):
        for name in ("well_known", "index", "changes", "incidents"):
            self.assertEqual([p.endswith("HTTP 404") for p in problems(**{name: None})], [True], name)
            self.assertNotEqual(problems(**{name: b"{"}), [], name)
            self.assertNotEqual(problems(**{name: []}), [], name)

    def test_the_host_must_list_the_feed_itself(self):
        self.assertIn("does not list", problems(well_known=directory())[0])
        self.assertIn("does not list", problems(well_known=directory(entry(url=HOME + "/other/")))[0])

    def test_publisher_and_countries_must_agree_with_the_index(self):
        self.assertIn("publisher.name", problems(entry(publisher={"name": "Someone else"}))[0])
        self.assertIn("leaves out", problems(entry(coverage={"countries": ["FR"]}))[0])

    def test_an_index_without_usable_sources(self):
        index = example("index.json")
        self.assertIn("no source", problems(index=dict(index, sources=[]))[0])
        self.assertIn("licence is empty", problems(index=dict(index, sources=[dict(index["sources"][0], licence=" ")]))[0])

    def test_incidents_outside_the_coverage(self):
        listed = entry()
        listed["coverage"] = dict(listed["coverage"], bbox=[20, 60, 21, 61])
        found = problems(listed)
        self.assertTrue(any("incidents.geojson" in p and "outside the bbox" in p for p in found), found)
        self.assertTrue(any("changes.json" in p and "outside the bbox" in p for p in found), found)

    def crowd(self, **changed):
        snapshot = example("incidents.geojson")
        feature = next(f for f in snapshot["features"] if f["properties"]["source"]["kind"] == "crowd")
        for name, value in changed.items():
            feature["properties"]["crowd"][name] = value
        return snapshot, feature

    def test_a_report_of_one_person_is_refused(self):
        self.assertNotEqual(problems(incidents=self.crowd(people=1)[0]), [])
        snapshot, feature = self.crowd()
        del feature["properties"]["crowd"]
        self.assertIn("at least two people", problems(incidents=snapshot)[0])

    def test_broken_snapshots(self):
        good = example("incidents.geojson")
        twice = dict(good, features=good["features"] + good["features"][:1])
        self.assertIn("id given twice", problems(incidents=twice)[0])
        for more in ({"features": None}, {"features": [None]}, {"type": "Feature"}, {"seq": True}, {"seq": -1}, {"epoch": ""}):
            self.assertNotEqual(problems(incidents=dict(good, **more)), [], more)

    def test_broken_changes(self):
        good = example("changes.json")
        self.assertGreaterEqual(len(good["changes"]), 2)
        for more in ({"floor": None}, {"seq": 0}, {"changes": good["changes"][::-1]}, {"changes": [None]},
                     {"changes": [dict(good["changes"][0], event="moved")]},
                     {"changes": [{"seq": 1, "event": "deleted", "item": {}}]},
                     {"changes": [{"seq": 1, "event": "created"}]}):
            self.assertNotEqual(problems(changes=dict(good, **more)), [], more)

    def test_an_old_or_undated_snapshot_is_a_note_not_a_problem(self):
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 60))
        self.assertEqual(cd.age_note(stamp), [])
        self.assertEqual(cd.age_note(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3 * cd.DAY_S))),
                         ["incidents.geojson was written 3 days ago"])
        self.assertEqual(len(cd.age_note(None)), 1)


class MainTest(unittest.TestCase):

    def run_main(self, document, *options, get=None, base=None):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "directory.json")
            path.write_text(json.dumps(document), encoding="utf-8")
            if base is not None:
                Path(folder, "base.json").write_text(json.dumps(base), encoding="utf-8")
                options += ("--base", str(Path(folder, "base.json")))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = cd.main([str(path), *options], get=get or site())
        return code, out.getvalue()

    def test_exit_codes(self):
        self.assertEqual(self.run_main(directory(entry()))[0], 0)
        self.assertEqual(self.run_main(directory(entry()), "--online")[0], 0)
        self.assertEqual(self.run_main(directory(entry()), "--online", get=site(index=None))[0], 1)
        self.assertEqual(self.run_main(directory(entry(), entry()))[0], 1)
        # a listed feed that is down does not block the pull request of another publisher
        self.assertEqual(self.run_main(directory(entry()), "--online", get=site(index=None), base=directory(entry()))[0], 0)

    def test_texts_of_a_feed_cannot_write_their_own_log_lines(self):
        index = copy.deepcopy(example("index.json"))
        index["sources"][0]["licence"] = "x\n::error::forged\x1b[31m"
        text = self.run_main(directory(entry()), "--online", get=site(index=index))[1]
        self.assertIn("forged", text)
        self.assertFalse(any(line.startswith("::") for line in text.splitlines()), text)
        self.assertNotIn("\x1b", text)


class FetchTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/moved":
                    self.send_response(302)
                    self.send_header("Location", "/ok")
                    self.end_headers()
                elif self.path == "/missing":
                    self.send_error(404)
                elif self.path == "/slow":
                    self.send_response(200)
                    self.end_headers()
                    with contextlib.suppress(OSError):
                        for _ in range(40):
                            self.wfile.write(b" ")
                            self.wfile.flush()
                            time.sleep(0.05)
                else:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"x" * 1000)

            def log_message(self, *_):
                pass

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.server.daemon_threads = True
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def refused(self, path, **options):
        with self.assertRaises(cd.Refused) as caught:
            cd.fetch(self.base + path, guard=lambda host: None, **options)
        return str(caught.exception)

    def test_a_file_is_read_whole(self):
        self.assertEqual(len(cd.fetch(self.base + "/ok", guard=lambda host: None, max_bytes=1000)), 1000)

    def test_bounds_and_refusals(self):
        self.assertIn("larger", self.refused("/ok", max_bytes=999))
        self.assertIn("redirects", self.refused("/moved"))
        self.assertIn("404", self.refused("/missing"))
        self.assertIn("took more", self.refused("/slow", max_seconds=0.2))

    def test_private_addresses_are_refused(self):
        with self.assertRaises(cd.Refused):
            cd.fetch(self.base + "/ok")
        for host in ("127.0.0.1", "10.0.0.1", "192.168.1.1", "169.254.169.254", "::1", "100.64.0.1", "::ffff:10.0.0.1"):
            with self.assertRaises(cd.Refused):
                cd.refuse_private(host)


if __name__ == "__main__":
    unittest.main()
