# Reference relay

A relay of [Road Presence Exchange](../PRESENCE.md), version 0.1 (draft), in one Python file with no dependency.
It is meant to be read, tried and run by anyone; it is small on purpose.

## Run it

Python 3.10 or later, nothing to install:

```sh
PRESENCE_OPERATOR_NAME="Example" PRESENCE_OPERATOR_CONTACT="relay@example.org" python3 relay/relay.py
```

It listens on `127.0.0.1:8086` and serves `/presence/v0/index.json`, `/presence/v0/presence` and
`/presence/v0/cells/{x}/{y}.json`. To see it live without any real rider, in another terminal:

```sh
python3 relay/demo_riders.py --relay http://127.0.0.1:8086/presence/v0/ --from 43.60,3.80 --to 43.70,3.95
sleep 180   # the riders stay silent for their first 500 to 1000 m
curl http://127.0.0.1:8086/presence/v0/cells/1838/1336.json
```

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `PRESENCE_OPERATOR_NAME` | required | Who runs the relay; shown in `index.json`. |
| `PRESENCE_OPERATOR_CONTACT` | required | An e-mail address or a page; shown in `index.json`. |
| `PRESENCE_HOST` | `127.0.0.1` | IPv4 address to listen on (the relay does not listen on IPv6; the HTTPS front can). |
| `PRESENCE_PORT` | `8086` | Port to listen on. |
| `PRESENCE_PREFIX` | `/presence/v0/` | Folder of the three addresses. |
| `PRESENCE_BBOX` | none | `west,south,east,north`: presences outside are refused. |
| `PRESENCE_COUNTRIES` | none | Two-letter codes, for `index.json` only. |
| `PRESENCE_KEYS_FILE` | none | A file with one write key per line (`#` starts a comment). Without it, anyone may write. |
| `PRESENCE_TRUST_FORWARDED` | `off` | `on`: take the sender's address from the first hop of `X-Forwarded-For`. |
| `PRESENCE_IDS_PER_ADDRESS` | `200` | Living identifiers one network address may hold; `0`: no limit. |
| `PRESENCE_POSTS_PER_MINUTE` | `600` | Messages one network address may send in a minute; `0`: no limit. |
| `PRESENCE_MAX_PRESENCES` | `100000` | Presences kept at once; beyond, new senders get `503`. |

Mobile networks put many phones behind one address, hence the generous defaults. An application that sends for
all its riders from one server needs higher limits per address, or `0`, and should be given a key.

A request has 10 seconds in all to arrive, whatever it does; the relay serves at most 512 connections at once
and closes the others at once.

## Behind an HTTPS front

The relay speaks plain HTTP on a local port; put it behind the HTTPS server you already have. On that server:

- refuse any address with a query string, and pass the three addresses only;
- **turn the access log off for this folder**: the cells a reader asks for and the address of a sender must not
  be kept, there or anywhere else;
- set `X-Forwarded-For` yourself and remove the one the client sent, then set `PRESENCE_TRUST_FORWARDED=on`.
  Leave it `off` when the relay is reached directly: otherwise anyone can choose the address it is counted under;
- let the 2-second cache of the answers work; do not cache `presence`.

## What the relay keeps

Presences live in the memory of the process for 30 seconds. An identifier that is no longer accepted is
remembered for 10 minutes, so that it cannot come back. Network addresses are held in memory only while they
count against the limits, at most a minute after the last message. Nothing is written to disk. The process
prints one line when it starts and, if a request fails inside the relay, one line with the kind of error and
nothing about the request. Restarting the relay forgets everything.

## What you declare by running one

That you keep no position, no identifier and no network address, in the relay or in front of it; that the
disclaimer of the protocol is shown by your `index.json`; and that you can be reached at the contact you give.
See sections 4 and 10 of [PRESENCE.md](../PRESENCE.md).

## Tests

```sh
python3 -m unittest discover -s relay
```
