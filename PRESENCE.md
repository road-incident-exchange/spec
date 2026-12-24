# Road Presence Exchange, version 0.1 (Draft)

**Draft.** This document may change until a second, independent implementation exists. Tell us what does not work
for you by opening an issue in this repository.

A small protocol by which a phone says where a cyclist, a walker or a horse rider is on the road, so that a
navigation application can warn a driver a few seconds before reaching them. It is a sister of
[Road Incident Exchange](SPEC.md): same spirit, another rhythm. The key words "must", "should" and "may" are used
in their usual sense.

## 1. What is and is not promised

Information only. A presence shows that a phone said it was there a few seconds ago. No alert does not mean
that the road is clear: most road users are not shown. Presences are not verified and may be wrong.

A presence is up to ten seconds late and about ten metres wide before the network adds its own delay. This
protocol announces that someone is near; it does not compute trajectories and is not a collision warning. An
application must never act on its own because of this data: no braking, no change of itinerary.

## 2. The three addresses

A **relay** is a server that receives presences and gives them back, cell by cell, for 30 seconds. Anyone may
run one. It serves three addresses over `https`, under a folder of its choice that ends with the version, for
example `https://example.org/presence/v0/`:

| Address | Use |
|---|---|
| `GET index.json` | Who runs the relay, where it accepts presences, its limits. |
| `POST presence` | An application says where its user is. |
| `GET cells/{x}/{y}.json` | Who is in that cell now. |

No address takes a query string: a relay answers 404 to any address that has one. JSON is UTF-8.

So that an application running in a browser can use a relay, every answer carries
`Access-Control-Allow-Origin: *`, and a relay answers `OPTIONS` on the three addresses, allowing the methods `GET`
and `POST` and the headers `Authorization` and `Content-Type`. A relay may answer `HEAD` where it answers `GET`.

## 3. The presence message

```json
{"id": "p3XkQ9aLm2Zt7VbN4cRy8w", "kind": "cyclist", "lat": 43.6102, "lon": 3.8767,
 "heading": 270, "speed": 22, "count": 1, "age_ms": 800}
```

| Member | Meaning |
|---|---|
| `id` | Required. Random, drawn by the application, at least 128 bits, 22 to 64 characters among `A-Z a-z 0-9 _ -`. It only lets the relay replace the previous presence of the same sender. **It is never given to readers.** |
| `kind` | Required. `cyclist`, `pedestrian`, `horse_rider` or `other`. |
| `lat`, `lon` | Required. WGS 84 degrees, four decimals (about 10 m). A relay rounds what is finer. |
| `heading` | Optional. Whole degrees clockwise from north, 0 to 359. |
| `speed` | Optional. Whole km/h, 0 to 99. |
| `count` | Optional. People travelling together as one group, 1 to 50; one phone may speak for the group. 1 when absent. |
| `age_ms` | Optional. Age of the position fix when the message is sent, 0 to 10000. 0 when absent. |
| `end` | `true` withdraws the presence at once. A withdrawal carries `id` and `end` and nothing else. |

No clock time of the phone is sent: the relay dates the presence with its own clock, less `age_ms`. No other
member is allowed, and there is no free text: a relay refuses a message with a member it does not know, or with
a member given twice. A whole number may be written `22` or `22.0`.

The body is JSON of at most 512 bytes, sent with `Content-Type: application/json`; a relay does not have to check
that header. The relay answers `204` with no body when it accepts.

## 4. What a relay enforces

| Rule | Value | Answer otherwise |
|---|---|---|
| Life of a presence | 30 seconds after its position fix (reception less `age_ms`) | it disappears by itself |
| Age of the position fix | at most 10 seconds (`age_ms` ≤ 10000) | `422` |
| Time between two presences with the same `id` (a withdrawal is never too soon) | at least 2 seconds | `429` |
| Life of an `id` | 10 minutes from its first message; once its presence has ended, by `end` or by itself, it is not accepted again | `410`: the application draws another |
| Size of the body | at most 512 bytes | `413` |
| Unknown member, wrong type, value out of range, outside the relay's coverage | | `422` |
| Write key required and missing or wrong (section 8) | | `401` |
| Too many identifiers or messages from one network address, or the relay is full | | `429`, `503` |

A refusal carries `{"error": "…"}` with a short fixed text. It never repeats what was sent.

What a sender does with a refusal: on `410`, draw a new `id` and go on; on `429` or `503`, send nothing for at
least 5 seconds; on `401`, `413` or `422`, stop, because the same message will be refused again.

A relay must:

- keep presences in memory only, and for no longer than 30 seconds; it may remember, in memory only and for
  10 minutes at most, the identifiers it no longer accepts and what it counts for each network address;
- write no position, no `id` and no network address of a sender or a reader to any log or file;
- offer no address that gives the past, a count over time or anything about one sender;
- give no `id` to readers, and no order that would tell senders apart (section 6);
- publish the disclaimer of section 1 in its `index.json`.

A relay may accept presences only inside an area (its coverage) and may lower `ttl`. It must not raise it.

## 5. What a sending application must do

A relay cannot see any of this. It is the duty of the application, and what its users trust it for.

- **Ask first.** Sharing is off until the user turns it on, after being told what section 9 says. While it is
  on, the application shows it.
- **Stay silent near the start.** Nothing is sent during the first 500 m of an outing, and for a further
  distance drawn at random for each outing, so that the silence lasts between 500 m and 1000 m. A fixed distance
  would draw a circle around the place the user left.
- **Stay silent in private zones.** The user can draw zones (home, work) of at least 500 m radius; nothing is
  sent inside them. The zone the application applies is not centred on the place it protects: when the zone is
  created, its centre is moved once, at random, by up to half its radius. Before sharing is first turned on, the
  application asks the user for the zone of their home, and tells them what section 9 says of an outing that
  ends outside any zone.
- **Stay silent when stopped.** Below 8 km/h for more than 30 seconds, the application stops sending; when the
  user moves again, it draws a new `id`.
- **Change `id`.** A new `id` at least every 10 minutes, and never one derived from the user, the phone or a
  previous `id`.
- **Send little.** One message every 3 to 5 seconds is enough; the relay refuses more than one every 2 seconds.
- **Withdraw.** Send `end` for the `id` in use whenever sending stops: when sharing is turned off, when the
  user stops or enters a private zone, and when a new `id` replaces it. An `id` that was withdrawn is never used
  again.

It should send only outside built-up areas. That is where a driver cannot see far and where the warning is
useful; in town it would be noise, and that is where most homes are.

An application may send through its own server instead of from the phone, so that the relay never sees the
network address of a rider.

## 6. Reading a cell

The world is cut into fixed cells of 0.1 degree. For a position rounded to four decimals, in whole-number
arithmetic (`div` is the whole division):

```
x = round((lon + 180) × 10000) div 1000    0 to 3599   (lon 180 belongs to 3599)
y = round((lat + 90) × 10000) div 1000     0 to 1799   (lat 90 belongs to 1799)
```

Do not compute `floor((lon + 180) × 10)` in floating point: it puts positions that lie exactly on a border, such
as longitude -179.9, in the cell below.

A cell is about 11 km from south to north and 8 km from west to east in France: one request for it says little
about where the reader is. A reader that follows an itinerary asks for one cell after another, and the moments it
changes cell give its route to within a cell; that is why a reader should go through its own server (below).

`GET cells/1838/1336.json` answers:

```json
{"format": "road-presence-exchange", "version": "0.1", "generated": "2026-12-24T14:00:00Z", "ttl": 30,
 "presences": [{"kind": "cyclist", "lat": 43.6102, "lon": 3.8767, "heading": 270, "speed": 22, "count": 1, "age": 4}]}
```

`age` is the whole number of seconds since the position fix. `heading`, `speed` and `count` are present when the
sender gave them. The order of `presences` is shuffled at every answer. A cell outside the relay's coverage is an
empty list; an address that is not a cell is `404`.

Reading needs no key and no identity. The answer carries `Cache-Control: public, max-age=2` and may be served
by any cache or intermediate server.

A reading application:

- **never sends its own position**, to a relay or to anyone else, in order to read;
- reads only while it guides a driver, at most every 3 seconds, and only the cells its itinerary crosses in the
  next kilometre;
- should read through its own server when it does not know the relay: a relay sees which cells an address asks
  for, and this document cannot prove that it forgets them;
- ignores a presence whose `age` is over the `ttl` of the answer.

A displaying application:

- says "cyclists within 500 m", never "the road is clear", and never shows the absence of an alert as a fact;
- should not alert in built-up areas;
- shows the disclaimer of the relay, or its own words to the same effect, where the user turns the alert on.

## 7. `index.json`

| Member | Meaning |
|---|---|
| `format` | `"road-presence-exchange"`. |
| `version` | `"0.1"`. |
| `generated` | UTC time of the answer. |
| `operator` | `name` and `contact` (an e-mail address or a page) of whoever runs the relay. |
| `coverage` | `countries` (ISO 3166-1 alpha-2) and `bbox` (`[west, south, east, north]`) where presences are accepted. Without `bbox`: everywhere. |
| `cell_degrees` | `0.1`. |
| `ttl` | Seconds a presence lives; 30 at most. |
| `limits` | `max_fix_age_ms`, `min_interval_s`, `id_life_s`, `max_body_bytes`: the values of section 4 as this relay applies them. |
| `write` | `"open"` or `"key"` (section 8). |
| `disclaimer` | The text of section 1. |
| `privacy` | What the operator declares about what the relay keeps. |

Readers ignore members they do not know.

## 8. Who may write

A relay is `open`, or asks each sending application for a key, sent as `Authorization: Bearer <key>`. A key
names an application, never a person; how an application obtains one is between it and the operator. Reading
never needs a key.

False presences are possible, with or without keys: anyone who can post can invent a rider. The consequence is a
false alert, which is why section 1 forbids acting on this data alone.

## 9. What this protocol does not protect

A presence is public for 30 seconds. Anyone can read a cell, and someone who reads it continuously can follow a
lone rider during the ride, without any identifier, simply because each position continues the previous one.

The rules of section 5 hide the start of an outing and the stops, and hide a place only if it lies inside a
private zone. **Without a private zone, the end of an outing is shown**: the rider is visible until they slow
down at their door, and the last presence stays there for 30 seconds. Even with the random distances of
section 5, someone who watches many outings of the same rider narrows down where they start. The rules do not
hide the route itself. A rider who does not want to be seen on the road must not share, and an application must
say all of this before sharing is turned on.

A relay also sees the network address of whoever posts and of whoever reads. Section 4 forbids keeping them; a
sender or a reader who does not know the relay can go through a server of its own (sections 5 and 6).

## 10. Finding relays and being listed

All of this is optional: a relay works without being listed anywhere.

[presence-directory.json](presence-directory.json) lists the relays known to this repository:

| Member | Meaning |
|---|---|
| `format` | `"road-presence-exchange-directory"`. |
| `version` | `"0.1"`. |
| `generated` | UTC time the document was written. |
| `relays` | A list of entries: `url` (the folder of the relay, over `https`, ending with `/`), `operator` (`name`, and `url` when there is a page), `coverage` as in section 7. |

To be listed, open a pull request that adds one entry. A person checks that the three addresses answer as this
document says and that the operator is who the entry names. **Being listed is not being trusted**: each
application chooses the relays it writes to and reads from. A relay that keeps positions, or that stops
answering for about a month, is removed; an operator can ask for removal at any time, without giving a reason.

## 11. Reference of this folder

- `schema/presence-message.schema.json`, `presence-cell.schema.json`, `presence-index.schema.json`,
  `presence-directory.schema.json`: JSON Schema (2020-12) of the four documents.
- `examples/presence-*.json`: one of each. They are invented and describe no real person.
- `relay/`: a reference relay in one Python file with no dependency, its tests, and a program that sends
  invented riders to try a relay. That folder is in the repository, not on this site; start with its `README.md`.

## 12. Versions

While the version is `0.x`, anything may change from one draft to the next, and the changes are listed here.
Drafts are served under `v0/`. From `1.0` on, served under `v1/`, the rule of Road Incident Exchange applies: adding an optional member never changes the version,
readers ignore members they do not know at the top level of an answer, and a change that breaks a reader or a
sender is served under another path (`v2/`).

A continuous connection (a stream instead of repeated reads) may be added later as a fourth address, without
changing the three of this version.
