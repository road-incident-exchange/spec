# Road Incident Exchange, version 1.0

Specification of the files, the incident format and the rule for reading them. The key words "must" and
"may" are used in their usual sense.

## 1. What is and is not promised

The information in a feed is for information only. **It does not replace road signs**, signals or official
notices. A feed may be incomplete, late or wrong, may be down, and has no legal value. Incidents of kind
`crowd` come from drivers and are not verified. Nothing in this format certifies that a road is open, closed or
suitable for a given vehicle. A consumer must not present an itinerary as certified because of this data.

## 2. The files

A feed is a folder of three static files, served with HTTP GET (and HEAD), for example under
`https://example.org/open/v1/`. The version of the format is in the path (see section 8).

| File | Content |
|---|---|
| `index.json` | Format name and version, `generated`, the `disclaimer`, the list of `sources` with their licence, the attribution to show and the date of their data, the `geometry_attribution` and its licence, and `links` to the two other files. |
| `incidents.geojson` | A GeoJSON `FeatureCollection`: the incidents in force now (the snapshot). |
| `changes.json` | The recent changes (30 minutes by default), numbered. |

### 2.1 `index.json`

Members: `format` (`"road-incident-exchange"`), `version` (`"1.0"`), `generated`, `disclaimer`, `sources`,
`coverage`, `publisher`, `geometry_attribution`, `geometry_licence`, `geometry_licence_url`, `links`. Each entry
of `sources` has `id`,
`kind`, `origin`, `licence`, `attribution`, and when the publisher knows them `licence_url` (where the licence
can be read) and `updated` (when the publisher last fetched that source's data, an instant in UTC: the date to
cite with the attribution; `generated` is the date of the file, not of each source).
`geometry_attribution` is the attribution to show for road geometry and road names that the publisher derived from
a database of its own choice rather than from the sources (section 6); the reference publisher writes
`"Road geometry and names © OpenStreetMap contributors, ODbL 1.0"`, with `geometry_licence` (`"ODbL 1.0"`) and
`geometry_licence_url` naming the licence of that geometry. `links` holds `incidents` and `changes`, file
names relative to `index.json`.

Two optional members help a reader choose a feed:

- `coverage`: the area the feed covers. `countries` is a non-empty list of ISO 3166-1 alpha-2 codes (`XK` for
  Kosovo); `bbox`, optional, is `[west, south, east, north]` in degrees (WGS 84), with west below east and south
  below north. `coverage` **must never understate the area**: a reader may leave a feed aside because of it, so
  list every country where an incident of the feed may be.
- `publisher`: who publishes the feed: `name` (required in the object) and `url` (a page of the publisher,
  optional).

### 2.2 `incidents.geojson`

`type` (`"FeatureCollection"`), `generated`, `epoch`, `seq`, `features` (an array of incidents, section 3).

### 2.3 `changes.json`

| Member | Meaning |
|---|---|
| `epoch` | String that names one numbering of changes. It changes when the publisher loses its state. |
| `generated` | UTC time of the last good copy of the publisher's main official source (for the reference publisher, the national feed of Bison Futé). It is not the time the file was written, and it does not date every source: another source may be older. |
| `floor` | The smallest `seq` from which this file guarantees the complete sequence of changes. |
| `seq` | The number of the last change. It only grows within one `epoch`. |
| `changes` | The recent changes, in order: 30 minutes by default. Trust `floor`, not a duration. |

Each entry of `changes` has `seq` (integer), `event` (`created`, `updated` or `deleted`) and `item`. For
`created` and `updated`, `item` is a complete incident (section 3). For `deleted`, `item` is `{"id": "..."}`,
and the entry may have a `reason`:

| Reason | Meaning |
|---|---|
| `ended` | The incident reached its end time. |
| `gone` | The source no longer lists it, or the publisher could no longer read the source. |
| `expired` | A driver report that was not reported again for long enough. |
| `official` | An official incident now covers the same place. |
| `denied` | Other drivers report that it is no longer there. |
| (none) | No reason is given. Do not assume one. |

A reader must treat an unknown `reason` as no reason, and an unknown `event` as a change it cannot interpret (section 4).

Notes for readers:

- The changes file is written before the snapshot. For a moment the snapshot may be one step behind the changes
  file: `incidents.geojson` has a lower `seq` than `changes.json`. Section 4 says what to do.
- `generated` is the age of the data of the main official source: when it is old, warn your users that the
  information may be out of date.
- A publisher may keep the incidents of a source that went silent for a while, flagged `geometry_verified: false`;
  when it gives the source up, they leave with the reason `gone`.
- The first file a publisher writes after it lost its state (new `epoch`) has no changes: read the snapshot.

## 3. The incident (`Feature`)

A GeoJSON `Feature` with members `type` (`"Feature"`), `id`, `geometry`, `properties`. The member order shown
here is the order the reference publisher writes; it carries no meaning.

- `id`: `"<source id>:<reference>"`, for example `rrn:000000-000000-001`. Stable while the incident exists,
  unique in a file. The source ids of the reference publisher are `rrn`, `dialog`, `dgt` and `reports`.
  An `id` names an entry of the source, not a fact on the road: a source may issue again, under new references,
  entries it already published. The feed then carries a `deleted` for each old `id` and a `created` for each new
  one, for the same closure on the same road. DiaLog did so for a batch of orders in December 2026 (127 orders,
  about 1,800 incidents, in a 26-hour sample). A reader that follows an incident over days should match it by
  place and dates, not by `id`.
- `geometry`: a `LineString` when the stretch of road is known, else a `Point`. **Coordinates are
  `[longitude, latitude]`**, in degrees (WGS 84), as in GeoJSON.

`properties`, in the order they are written. "Required" means always present.

| Property | Type | Required | Meaning |
|---|---|---|---|
| `category` | string | yes | `closure`, `works` or `info`. Treat any other value as `info`. For a crowd incident it follows `type`: `closure` and `works` as they are, `accident` as `info`. |
| `datex_type` | string | no | The DATEX II record type of the source, verbatim (for example `RoadOrCarriagewayOrLaneManagement`, `Accident`). Matches `[A-Za-z0-9]{1,64}`. Absent when the source has no such type. |
| `type` | string | no | Crowd incidents only: `closure`, `accident` or `works`. |
| `label` | string | yes | Short human text. |
| `label_lang` | string | yes | Language of `label`, currently `fr`. |
| `road` | string | no | Road name or number. For a crowd incident, the name of the road the report was placed on (from the publisher's road database). |
| `start` | string | no | UTC start time, as given by the source. A crowd incident has no `start`. |
| `end` | string | no | UTC expected end. Absent when unknown. For a crowd incident it is rounded down to 5 minutes. |
| `direction` | string | no | `both`, `positive` or `negative` (the direction of the geometry). |
| `restrictions` | object | no | What the source states: `max_weight_t`, `max_height_m`, `max_length_m`, `max_width_m` (finite numbers above 0) and `vehicle_types`, `exceptions` (arrays of strings). Only members that are given. |
| `geometry_verified` | boolean | yes | `true` when the geometry passed the publisher's confidence check. `false` means it may be approximate (a point, or a stretch derived from the source). Always `false` for a crowd incident. |
| `geometry_origin` | string | no | Where the geometry comes from: `source` when it is the source's own (under `source.licence`), `openstreetmap` when the publisher derived it from OpenStreetMap (under `geometry_licence` of `index.json`). A publisher that derives geometry from another database names it here. When absent, treat the geometry as derived by the publisher. |
| `source` | object | yes | `kind`, `origin`, `ref`, `licence`. See below. |
| `crowd` | object | no | Crowd incidents only: `people` (number of drivers, at least 2) and `last` (time of the last report, UTC, rounded down to 5 minutes; always present). |

`source.kind`:

- `official`: from a public authority's open data. `origin` names it (for example `Bison Futé`, `DiaLog`, `DGT`).
- `crowd`: reported by drivers of the publisher's application. Not verified.
- `peer`: taken from another feed by a consumer that republishes it (section 9).

`source.ref` is the identifier in the origin. `source.licence` is the licence of the incident's facts, as the
source states them (what, when, where). Road geometry and names the publisher derived itself fall under
`geometry_attribution` (section 6): for the reference publisher, a `LineString` of `rrn` or `dgt` with
`geometry_verified: true` is a route computed on OpenStreetMap, and the point and `road` of a crowd incident are
placed on OpenStreetMap. DiaLog's lines are DiaLog's own. Each incident says which case it is in
`geometry_origin`, so that a consumer can tell them apart without knowing the publisher.

Optional properties that have no value are left out, never written as `null`.

**Times.** Every time is an UTC instant to the second, written `YYYY-MM-DDTHH:MM:SSZ`. Times of official incidents
(`start`, `end`) are those of the source, not rounded. For a crowd incident, `end` and `crowd.last` are rounded
down to 5 minutes, and there is no `start`. This rounding limits what a single file reveals; it does not hide
when a report was made from a reader that polls (section 5).

### What a feed does not contain

The reference publisher publishes a driver report once at least two drivers have reported it; its internal
stage is never exposed. It does not publish: a report that fewer than two people made; reports about rest areas or similar places; any person identifier; the
direction of travel of a reporter; the internal level of a report. Another publisher is free to
choose, but should follow the privacy section below.

## 4. The reading rule

A reader keeps the `epoch` and the last `seq` it has applied. Starting with nothing:

1. Read `incidents.geojson`. Keep its `epoch` and `seq`, and its incidents (by `id`).
2. Read `changes.json`. Then:
   - **reload the snapshot** (go back to step 1) when the `epoch` differs from yours, when your `seq` is below
     `floor` minus 1 (you missed changes that are no longer listed), or when the `seq` of the file is below
     yours (the publisher went back);
   - otherwise apply, in order, the changes whose `seq` is above yours, and keep the new last `seq`.
3. Poll step 2 again later (see Polling).

Applying a change: `created` and `updated` set the incident with that `id` (an `updated` for an unknown `id`
inserts it); `deleted` removes it (a `deleted` for an unknown `id` is ignored).

Failures:

- A file that cannot be read whole (truncated, not valid JSON, a change you cannot interpret): reload the
  snapshot.
- An HTTP error or no answer: keep what you have, and try again later. Do not discard incidents because a
  request failed. After a failed request, or a reload that did not help, wait at least one polling interval
  before trying again; never loop.
- The snapshot and the changes file carry different `epoch` values (the files are being rewritten): keep what
  you have and try again at the next poll.
- The snapshot is briefly behind the changes file (its `seq` is lower than the file's, section 2.3): no reload is
  needed. Keep its `epoch` and `seq`, and apply the changes above your `seq` from the changes file.

### Polling

Do not poll faster than the cache lifetime of the files you read. A publisher should serve the files with a
short cache lifetime (the reference server uses `Cache-Control: public, max-age=15`) and, for a public feed,
`Access-Control-Allow-Origin: *`. Every 15 to 60 seconds is reasonable; 30 seconds is a sensible rhythm. The
files are plain static files: use standard HTTP caching (ETag / Last-Modified) when your client supports it;
gzip is negotiated by Accept-Encoding. Read `index.json` once in a while, for example when you start. The files
are read-only: only GET and HEAD are meant to work.

## 5. Privacy

A feed is the same for every reader and needs no identity or position to be read. It contains no person
identifier. A report of a single person is not published: a crowd incident appears only once two drivers
reported it, so its appearance marks the second report, never a first, lone one. The point of a crowd incident is
where the first report was made, snapped to the road when the publisher could place it.

The times of crowd incidents are those of the last report, rounded down to 5 minutes. That rounding limits what a
single file reveals. It does not limit what a continuous reader can observe: a reader that polls sees a `created`
or `updated` change appear shortly after the report that caused it, so the moment of the last report is
observable to within the polling interval. The same holds for a `deleted` with the reason `denied`: it marks a
driver's "no longer there" to within a light pass of the publisher (15 seconds for the reference publisher).
Even without polling, HTTP `Last-Modified` gives the second of the last write of each file, and comparing
`index.json` (written at full passes only) with `incidents.geojson` shows a crowd change within 5 minutes.

## 6. Attribution and licences

Show, for every source whose incidents you display, the `attribution` text from `index.json`, and, when you
display the geometry or the road names, the `geometry_attribution`. The licences are in [LICENSE.md](LICENSE.md).
`source.licence` covers the facts of an incident; road geometry and names derived from OpenStreetMap (section 3)
are under the ODbL 1.0, whose attribution is `geometry_attribution`. If you keep or republish geometry whose
`geometry_origin` is `openstreetmap`, the ODbL applies to that geometry, share-alike included; the facts of the
incidents stay under `source.licence`. If you want none of it, keep only the incidents whose `geometry_origin`
is `source`. Cite each source with its `attribution` and, when given, its `updated` date.

## 7. Reference of this folder

- `schema/incident.schema.json`: JSON Schema (2020-12) of one incident.
- `schema/index.schema.json`: JSON Schema of `index.json`.
- `schema/directory.schema.json`: JSON Schema of a directory of feeds (section 10).
- `examples/`: the three files of a feed and a directory (`directory.json`), generated by the code of the
  reference publisher from synthetic items. They contain no real incident and no real driver.

## 8. Versions

Adding an optional property, a vocabulary value or a member never changes the version: **readers must ignore
members they do not know**. A change that breaks a reader (removing or renaming a member, changing a type or
the reading rule) is a new major version, served under another path (`v2/`). `version` in `index.json` says
which one a feed follows.

## 9. Publish your own feed

Serve the same three files under a path of yours (`/open/v1/`).

- Use your own `source.origin`, and `source.kind` `official` if you are the authority that issues the data,
  or `crowd` if the incidents come from reports of your users. Give each source its `licence` and add its
  `attribution` to `index.json`.
- Make `id` values stable and unique in the file; follow section 4 so that `epoch`, `seq` and `floor` mean the
  same as here.
- Apply the privacy rules of section 5. Do not publish what identifies a person.
- Keep the disclaimer of section 1 in `index.json`.
- A consumer that republishes someone else's feed marks each incident `source.kind: "peer"` and keeps the
  original `origin`, `ref` and `licence`.

## 10. Finding feeds

All of this is optional: a feed works without being listed anywhere.

A **directory** is a JSON document that lists feeds:

| Member | Meaning |
|---|---|
| `format` | `"road-incident-exchange-directory"`. |
| `version` | `"1.0"`. |
| `generated` | UTC time the document was written. |
| `feeds` | A list of entries. |

Each entry has `url` (the folder of the feed, where its `index.json` is, over `https`), `publisher` and
`coverage`, both in the forms of section 2.1. This specification describes the document; it names no host for it.

A site that publishes one or more feeds may announce them at `/.well-known/road-incident-exchange.json`: a
directory limited to its own feeds.

**Discovering is not trusting.** A listed feed is a candidate and nothing more. Each consumer chooses which feeds
it reads, and how far it relies on each one; being listed says nothing about the quality or the licence of a
feed. A consumer never has to announce itself. An incident a consumer republishes is marked `peer` and keeps its
`origin`, `ref` and `licence` (section 9).
