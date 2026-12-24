"""Tests of the Road Presence Exchange document, schemas and examples. Run: python3 -m unittest discover -s tools"""

import copy
import json
import unittest

import check_directory as cd

ROOT = cd.ROOT
DISCLAIMER = ("Information only. A presence shows that a phone said it was there a few seconds ago. No alert does not "
              "mean that the road is clear: most road users are not shown. Presences are not verified and may be wrong.")
NEW_FILES = ["PRESENCE.md", "presence-directory.json", "examples/presence-message.json", "examples/presence-cell.json",
             "examples/presence-index.json", "schema/presence-message.schema.json", "schema/presence-cell.schema.json",
             "schema/presence-index.schema.json", "schema/presence-directory.schema.json", "relay/relay.py",
             "relay/demo_riders.py", "relay/README.md"]
ID = "p3XkQ9aLm2Zt7VbN4cRy8w"


def load(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def closed(value, schema, root, path="$"):
    """Members that a schema with `additionalProperties: false` does not name (check_directory.conforms skips them)."""
    if "$ref" in schema:
        target = root
        for part in schema["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        return closed(value, target, root, path)
    errors = []
    if "oneOf" in schema and not any(not cd.conforms(value, sub, root, path) and not closed(value, sub, root, path)
                                     for sub in schema["oneOf"]):
        errors.append(f"{path}: matches none of the forms allowed")
    if isinstance(value, dict):
        known = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            errors += [f"{path}: {name} is not allowed" for name in value if name not in known]
        for name, sub in known.items():
            if name in value:
                errors += closed(value[name], sub, root, f"{path}.{name}")
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            errors += closed(item, schema["items"], root, f"{path}[{i}]")
    return errors


def problems(value, name):
    schema = load(f"schema/presence-{name}.schema.json")
    return cd.conforms(value, schema, schema) + closed(value, schema, schema)


class PresenceExamplesTest(unittest.TestCase):
    def test_examples_conform(self):
        for name in ("message", "cell", "index"):
            with self.subTest(name):
                self.assertEqual(problems(load(f"examples/presence-{name}.json"), name), [])
        self.assertEqual(problems(load("presence-directory.json"), "directory"), [])

    def test_directory_entry_conforms(self):
        doc = load("presence-directory.json")
        doc["relays"] = [{"url": "https://example.org/presence/v0/", "operator": {"name": "Example"},
                          "coverage": {"countries": ["FR"], "bbox": [-5.5, 41.0, 9.8, 51.2]}}]
        self.assertEqual(problems(doc, "directory"), [])
        del doc["relays"][0]["operator"]
        self.assertNotEqual(problems(doc, "directory"), [])

    def test_cell_with_id_is_refused(self):
        cell = load("examples/presence-cell.json")
        cell["presences"][0]["id"] = ID
        self.assertNotEqual(problems(cell, "cell"), [])

    def test_message_with_unknown_member_is_refused(self):
        message = load("examples/presence-message.json")
        message["name"] = "x"
        self.assertNotEqual(problems(message, "message"), [])

    def test_end_message_needs_only_id(self):
        self.assertEqual(problems({"id": ID, "end": True}, "message"), [])
        self.assertNotEqual(problems({"id": ID, "end": True, "kind": "cyclist"}, "message"), [])
        self.assertNotEqual(problems({"id": ID}, "message"), [])

    def test_message_limits(self):
        good = load("examples/presence-message.json")
        for member, value in (("lat", 91), ("lon", -181), ("heading", 360), ("speed", 100), ("speed", 12.5),
                              ("count", 0), ("count", 51), ("age_ms", 10001), ("kind", "car"), ("id", "short"),
                              ("id", "a/b" * 10)):
            with self.subTest(member=member, value=value):
                bad = copy.deepcopy(good)
                bad[member] = value
                self.assertNotEqual(problems(bad, "message"), [])

    def test_index_example_carries_the_disclaimer(self):
        self.assertEqual(load("examples/presence-index.json")["disclaimer"], DISCLAIMER)

    def test_document_states_the_fixed_values(self):
        text = " ".join((ROOT / "PRESENCE.md").read_text(encoding="utf-8").split())
        for needed in ("0.1", "30 seconds", "10 minutes", "500 m", "8 km/h", "512 bytes", "Draft", DISCLAIMER,
                       "round((lon + 180) × 10000) div 1000", "round((lat + 90) × 10000) div 1000",
                       "between 500 m and 1000 m", "Without a private zone", "not accepted again",
                       "Access-Control-Allow-Origin", "over the `ttl`"):
            with self.subTest(needed):
                self.assertIn(needed, text)

    def test_document_names_nobody(self):
        for path in NEW_FILES:
            text = (ROOT / path).read_text(encoding="utf-8").lower()
            for word in ("github.com", "snailway", "x-snailway"):
                with self.subTest(path=path, word=word):
                    self.assertNotIn(word, text)

    def test_site_menu_links_presence(self):
        layout = (ROOT / "_layouts" / "default.html").read_text(encoding="utf-8")
        self.assertIn('<a href="{{ "/PRESENCE.html" | relative_url }}">Presence</a>', layout)

    def test_relay_folder_excluded_from_site(self):
        self.assertIn("exclude: [tools, relay]", (ROOT / "_config.yml").read_text(encoding="utf-8"))

    def test_links_of_the_document_exist(self):
        import re
        text = (ROOT / "PRESENCE.md").read_text(encoding="utf-8")
        for target in re.findall(r"\]\(([^)#]+)\)", text):
            with self.subTest(target):
                self.assertTrue((ROOT / target).exists())
                self.assertFalse(target.startswith(("relay/", "tools/")), "not served by the site")


if __name__ == "__main__":
    unittest.main()
