#!/usr/bin/env python3
"""Checks directory.json, and with --online the feeds it lists. Standard library only.

  check_directory.py                       the form of the directory
  check_directory.py --online              also reads every feed listed
  check_directory.py --online --base OLD   reads only the feeds that are new or changed since the directory OLD

Exit code: 0 all good, 1 a problem was found, 2 wrong usage. The feeds come from servers nobody here controls: every
request is bounded, private addresses are refused, and their texts are escaped before they are printed.
"""

import argparse
import calendar
import ipaddress
import json
import re
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
WELL_KNOWN = "/.well-known/road-incident-exchange.json"
USER_AGENT = "road-incident-exchange-check"
MAX_BYTES = 32 * 1024 * 1024
TIMEOUT_S = 20       # for one network operation
MAX_SECONDS = 60     # for one file
MAX_PROBLEMS = 20    # shown for one feed
DAY_S = 86400

IMPLEMENTED = {"$ref", "type", "const", "enum", "pattern", "minimum", "maximum", "exclusiveMinimum", "minItems",
               "maxItems", "prefixItems", "items", "required", "properties", "oneOf"}
ANNOTATIONS = {"$schema", "$id", "$defs", "title", "description", "examples", "format", "additionalProperties"}
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


class Refused(Exception):
    """A file that cannot be fetched or used; the text says why."""


def shown(value) -> str:
    """A text from elsewhere, safe to print on one line of a log: ASCII, no control character, bounded."""
    return ascii(str(value)[:200])[1:-1]


# --- schemas ---------------------------------------------------------------------------------------------------------

def _is(value, name: str) -> bool:
    if name in ("number", "integer"):
        return isinstance(value, int if name == "integer" else (int, float)) and not isinstance(value, bool)
    return isinstance(value, TYPES[name])


def conforms(value, schema: dict, root: dict, path: str = "$") -> list[str]:
    """Errors of `value` against the part of JSON Schema that the files of schema/ use."""
    unknown = set(schema) - IMPLEMENTED - ANNOTATIONS
    if unknown:
        raise AssertionError(f"{path}: schema keyword not implemented here: {sorted(unknown)}")
    if "$ref" in schema:
        target = root
        for part in schema["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        return conforms(value, target, root, path)
    if "type" in schema:
        wanted = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_is(value, name) for name in wanted):
            return [f"{path}: not of type {' or '.join(wanted)}"]
    errors = []
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: must be {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: must be one of {schema['enum']}")
    if isinstance(value, str) and "pattern" in schema and not re.search(schema["pattern"], value):
        errors.append(f"{path}: does not match {schema['pattern']}")
    if _is(value, "number"):
        if value < schema.get("minimum", value) or value > schema.get("maximum", value):
            errors.append(f"{path}: out of range")
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            errors.append(f"{path}: must be above {schema['exclusiveMinimum']}")
    if isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", len(value)):
            errors.append(f"{path}: wrong number of items")
        for i, (item, sub) in enumerate(zip(value, schema.get("prefixItems", []))):
            errors += conforms(item, sub, root, f"{path}[{i}]")
        if "items" in schema:
            for i, item in enumerate(value):
                errors += conforms(item, schema["items"], root, f"{path}[{i}]")
    if isinstance(value, dict):
        errors += [f"{path}: {name} is missing" for name in schema.get("required", []) if name not in value]
        for name, sub in schema.get("properties", {}).items():
            if name in value:
                errors += conforms(value[name], sub, root, f"{path}.{name}")
    if "oneOf" in schema and sum(not conforms(value, sub, root, path) for sub in schema["oneOf"]) != 1:
        errors.append(f"{path}: matches none of the forms allowed")
    return errors


def against(value, name: str) -> list[str]:
    schema = _schemas.get(name)
    if schema is None:
        schema = _schemas[name] = json.loads((ROOT / "schema" / f"{name}.schema.json").read_text(encoding="utf-8"))
    return conforms(value, schema, schema)


_schemas: dict = {}


def parsed(body: bytes):
    """The JSON of a file: UTF-8, no member given twice, no NaN or Infinity."""
    def unique(pairs):
        out = dict(pairs)
        if len(out) != len(pairs):
            raise ValueError("a member is given twice")
        return out

    def refuse(name):
        raise ValueError(f"{name} is not JSON")

    try:
        return json.loads(body.decode("utf-8"), object_pairs_hook=unique, parse_constant=refuse)
    except (ValueError, RecursionError) as error:
        raise Refused(f"not valid JSON ({shown(error)})") from None


# --- the directory ---------------------------------------------------------------------------------------------------

def url_problem(url: str) -> str | None:
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return "is not an address"
    if not re.fullmatch(r"[\x21-\x7e]+", url) or "\\" in url:
        return "holds a space or a character that must be escaped"
    if parts.scheme != "https" or not host:
        return "must start with https://"
    if parts.username is not None or parts.password is not None:
        return "must not hold a user name"
    if port not in (None, 443):
        return "must use the usual port"
    if "?" in url or "#" in url:
        return "must have neither ? nor #"
    if not parts.path.endswith("/"):
        return "must be a folder and end with /"
    if any(part in (".", "..") for part in parts.path.split("/")):
        return "must not hold . or .."
    if host != parts.netloc.removesuffix(":443"):
        return "must have its host in lower case"
    if not re.fullmatch(r"([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]", host):
        return "must name a public host"
    return None


def coverage_problem(coverage: dict) -> str | None:
    box = coverage.get("bbox")
    if box and not (box[0] < box[2] and box[1] < box[3]):
        return "bbox must be [west, south, east, north]"
    if len(set(coverage["countries"])) != len(coverage["countries"]):
        return "a country is given twice"
    return None


def directory_problems(directory) -> list[str]:
    problems = against(directory, "directory")
    if problems:
        return problems
    seen = set()
    for i, entry in enumerate(directory["feeds"]):
        where = f"$.feeds[{i}]"
        fault = url_problem(entry["url"])
        if fault:
            problems.append(f"{where}.url {fault}")
        if entry["url"] in seen:
            problems.append(f"{where}.url is listed twice")
        seen.add(entry["url"])
        if not entry["publisher"]["name"].strip():
            problems.append(f"{where}.publisher.name is empty")
        page = entry["publisher"].get("url")
        if page is not None and not re.match(r"https?://[^\s/]", page):
            problems.append(f"{where}.publisher.url is not a web address")
        fault = coverage_problem(entry["coverage"])
        if fault:
            problems.append(f"{where}.coverage: {fault}")
    return problems


# --- the network -----------------------------------------------------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        fp.close()
        raise Refused(f"redirects (HTTP {code}); give the final address")


def refuse_private(host: str) -> None:
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError):
        raise Refused("the host has no address") from None
    addresses = [ipaddress.ip_address(a.partition("%")[0]) for a in found]
    if not addresses or not all((getattr(a, "ipv4_mapped", None) or a).is_global for a in addresses):
        raise Refused("the host is not on the public Internet")


def fetch(url: str, *, guard=refuse_private, max_bytes: int = MAX_BYTES, max_seconds: float = MAX_SECONDS) -> bytes:
    guard(urlsplit(url).hostname)
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
    end = time.monotonic() + max_seconds
    try:
        with opener.open(request, timeout=TIMEOUT_S) as answer:
            body = bytearray()
            while piece := answer.read1(65536):
                body += piece
                if len(body) > max_bytes:
                    raise Refused(f"is larger than {max_bytes} bytes")
                if time.monotonic() > end:
                    raise Refused(f"took more than {max_seconds:g} seconds")
            return bytes(body)
    except urllib.error.HTTPError as error:
        error.close()
        raise Refused(f"answers HTTP {error.code}") from None
    except Refused:
        raise
    except Exception as error:  # a hostile server can make the HTTP library raise about anything
        raise Refused(f"cannot be read ({type(error).__name__})") from None


# --- a feed ----------------------------------------------------------------------------------------------------------

def positions(feature) -> list:
    geometry = feature["geometry"]
    return [geometry["coordinates"]] if geometry["type"] == "Point" else geometry["coordinates"]


def incident_problems(feature, where: str, coverage: dict) -> list[str]:
    problems = [e.replace("$", where, 1) for e in against(feature, "incident")]
    if problems:
        return problems
    kind, crowd = feature["properties"]["source"]["kind"], feature["properties"].get("crowd")
    if kind == "crowd" and (crowd is None or crowd["people"] < 2):
        problems.append(f"{where}: a driver report needs at least two people")
    box = coverage.get("bbox")
    if box and not all(box[0] <= p[0] <= box[2] and box[1] <= p[1] <= box[3] for p in positions(feature)):
        problems.append(f"{where}: outside the bbox of the directory")
    return problems


def header_problems(doc, name: str) -> list[str]:
    if not isinstance(doc, dict):
        return [f"{name}: not an object"]
    problems = []
    if not isinstance(doc.get("epoch"), str) or not doc["epoch"]:
        problems.append(f"{name}: epoch is missing")
    for member in ("seq", "floor") if name == "changes.json" else ("seq",):
        if not _is(doc.get(member), "integer") or doc[member] < 0:
            problems.append(f"{name}: {member} must be a whole number")
    return problems


def snapshot_problems(doc, coverage: dict) -> list[str]:
    name = "incidents.geojson"
    problems = header_problems(doc, name)
    if problems:
        return problems
    if doc.get("type") != "FeatureCollection" or not isinstance(doc.get("features"), list):
        return [f"{name}: not a FeatureCollection"]
    seen = set()
    for i, feature in enumerate(doc["features"]):
        found = incident_problems(feature, f"{name} features[{i}]", coverage)
        if not found and feature["id"] in seen:
            found = [f"{name} features[{i}]: id given twice"]
        if not found:
            seen.add(feature["id"])
        problems += found
    return problems


def changes_problems(doc, coverage: dict) -> list[str]:
    name = "changes.json"
    problems = header_problems(doc, name)
    if problems:
        return problems
    if not isinstance(doc.get("changes"), list):
        return [f"{name}: changes is missing"]
    last = None
    for i, change in enumerate(doc["changes"]):
        where = f"{name} changes[{i}]"
        if not isinstance(change, dict) or not _is(change.get("seq"), "integer"):
            problems.append(f"{where}: seq is missing")
            continue
        if (last is not None and change["seq"] <= last) or change["seq"] > doc["seq"]:
            problems.append(f"{where}: seq out of order")
        last = change["seq"]
        if change.get("event") == "deleted":
            item = change.get("item")
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                problems.append(f"{where}: item.id is missing")
        elif change.get("event") in ("created", "updated"):
            problems += incident_problems(change.get("item"), f"{where}.item", coverage)
        else:
            problems.append(f"{where}: unknown event")
    return problems


def index_problems(index, entry: dict) -> list[str]:
    problems = [e.replace("$", "index.json", 1) for e in against(index, "index")]
    if problems:
        return problems
    if not index["sources"]:
        problems.append("index.json: no source")
    for i, source in enumerate(index["sources"]):
        for member in ("licence", "attribution"):
            if not source[member].strip():
                problems.append(f"index.json: sources[{i}].{member} is empty")
    if index["links"] != dict(index["links"], incidents="incidents.geojson", changes="changes.json"):
        problems.append("index.json: links must name incidents.geojson and changes.json")
    if index.get("publisher", {}).get("name") != entry["publisher"]["name"]:
        problems.append("index.json: publisher.name is not the one of the directory")
    missing = set(index.get("coverage", {}).get("countries", [])) - set(entry["coverage"]["countries"])
    if missing:
        problems.append(f"the directory leaves out countries of index.json: {', '.join(sorted(missing))}")
    return problems


def feed_problems(entry: dict, get=fetch) -> tuple[list[str], list[str]]:
    """(problems, notes for the person who reviews) of one feed of a directory whose form is right."""
    problems, notes, docs = [], [], {}
    host = "https://" + urlsplit(entry["url"]).hostname
    for name, url in ((WELL_KNOWN, host + WELL_KNOWN), *((n, entry["url"] + n) for n in
                      ("index.json", "changes.json", "incidents.geojson"))):
        try:
            docs[name] = parsed(get(url))
        except Refused as error:
            problems.append(f"{name}: {error}")
    if WELL_KNOWN in docs:
        faults = directory_problems(docs[WELL_KNOWN])
        if faults:
            problems += [f"{WELL_KNOWN}: {fault}" for fault in faults]
        elif entry["url"] not in {feed["url"] for feed in docs[WELL_KNOWN]["feeds"]}:
            problems.append(f"{WELL_KNOWN}: does not list {entry['url']}")
    if "index.json" in docs:
        faults = index_problems(docs["index.json"], entry)
        problems += faults
        if not faults:
            notes += [f"source {s['id']} ({s['kind']}): licence {s['licence']}" for s in docs["index.json"]["sources"]]
    if "changes.json" in docs:
        problems += changes_problems(docs["changes.json"], entry["coverage"])
    if "incidents.geojson" in docs:
        faults = snapshot_problems(docs["incidents.geojson"], entry["coverage"])
        problems += faults
        if not faults:
            notes.append(f"{len(docs['incidents.geojson']['features'])} incidents")
            notes += age_note(docs["incidents.geojson"].get("generated"))
    return problems, notes


def age_note(generated) -> list[str]:
    try:
        age = time.time() - calendar.timegm(time.strptime(generated, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError, OverflowError):
        return ["incidents.geojson has no usable generated time"]
    return [f"incidents.geojson was written {age / DAY_S:.0f} days ago"] if age > DAY_S else []


def to_read(directory: dict, base: dict | None) -> list[dict]:
    known = base.get("feeds", []) if isinstance(base, dict) else []
    return [entry for entry in directory["feeds"] if entry not in known]


def main(argv=None, get=fetch) -> int:
    parser = argparse.ArgumentParser(description="Checks the directory of feeds.")
    parser.add_argument("directory", nargs="?", type=Path, default=ROOT / "directory.json")
    parser.add_argument("--online", action="store_true", help="also read the feeds")
    parser.add_argument("--base", type=Path, help="with --online: only the feeds that are not in this older directory")
    args = parser.parse_args(argv)
    try:
        directory = parsed(args.directory.read_bytes())
        base = parsed(args.base.read_bytes()) if args.base else None
    except (OSError, Refused) as error:
        print(f"FAIL {shown(error)}")
        return 1
    problems = directory_problems(directory)
    for problem in problems[:MAX_PROBLEMS]:
        print(f"FAIL directory: {shown(problem)}")
    if problems:
        return 1
    print(f"ok   directory: {len(directory['feeds'])} feeds")
    failed = False
    for entry in to_read(directory, base) if args.online else []:
        problems, notes = feed_problems(entry, get)
        failed |= bool(problems)
        print(f"{'FAIL' if problems else 'ok  '} {shown(entry['url'])}")
        for line in problems[:MAX_PROBLEMS]:
            print(f"     - {shown(line)}")
        if len(problems) > MAX_PROBLEMS:
            print(f"     - and {len(problems) - MAX_PROBLEMS} more")
        for line in notes[:MAX_PROBLEMS]:
            print(f"     . {shown(line)}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
