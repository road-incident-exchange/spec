# Licences

This repository and the feeds hold several kinds of content. Each has its own licence:

| Content | Licence |
|---|---|
| The incidents of a feed | that of each source, see below |
| README.md, SPEC.md, DIRECTORY.md and this file | CC BY 4.0 |
| `schema/`, `examples/`, `tools/`, `.github/` | MIT |
| `directory.json` | CC0 1.0 |

## The data of a feed

The incidents in a feed belong to their sources, under the licence each source gives. The licence of an
incident is in its `properties.source.licence`, and the attribution to show is in `index.json`
(`sources[].attribution`). A consumer that republishes data keeps both.

| Source id | Origin | Licence | Attribution to give |
|---|---|---|---|
| `rrn` | Bison Futé | Licence Ouverte 2.0 | Directions interdépartementales des routes (Bison Futé), Licence Ouverte 2.0 |
| `dialog` | DiaLog | Licence Ouverte 2.0 | DiaLog (DGITM), Licence Ouverte 2.0 |
| `dgt` | DGT | CC BY | DGT (Dirección General de Tráfico), CC BY |
| `reports` | conducteurs Snailway (driver reports) | Licence Ouverte 2.0 | Conducteurs Snailway, Licence Ouverte 2.0 |

The producers are named as their own dataset pages name them (read on 2026-12-21): the Directions
interdépartementales des routes for the national road events distributed under the Bison Futé name, and the DGITM
(the ministry's directorate that runs DiaLog) for DiaLog. DiaLog adds that its data has no legal value: only the
order itself is binding.

The Licence Ouverte 2.0 (Etalab, https://spdx.org/licenses/etalab-2.0.html) asks you to name
the source and the date of the last update of the data: that date is `sources[].updated` in `index.json`. CC BY
asks you to name the author (here "DGT"); the Spanish access point states "CC BY" without a version, so no
licence address is given for it (`licence_url` is absent). The DGT dataset page (read on 2026-12-22, on a copy
of 2026-12-06 because the access point was down) says "License: Creative Commons Attribution", "Licence and Free of
charge", and gives as its condition for use the legal notice of the DGT website
(https://www.dgt.es/contenido/aviso-legal/, dated 10 February 2022). That notice sets no further condition on
reusing the data; it says that the DGT does not guarantee that the information is free of errors or up to date, and
that its use is the user's own responsibility. Driver reports of Snailway are released under the
Licence Ouverte 2.0, like the French official sources. The sentence to quote:

> Incidents reported by Snailway drivers, published under the Licence Ouverte 2.0: cite "Conducteurs Snailway"
> and the date of the data.

A feed published by someone else carries its own sources and licences in its own `index.json`.

### Road geometry and road names

`source.licence` covers the facts of an incident as its source states them. Some geometry is not the source's: the
reference publisher places the stretches of Bison Futé and DGT on the road with a router working on OpenStreetMap
data (a `LineString` with `geometry_verified: true`), and places a crowd incident's point and `road` on
OpenStreetMap too. That geometry and those names derive from OpenStreetMap, © OpenStreetMap contributors, under the
Open Database License (ODbL) 1.0. `index.json` gives the attribution to show in `geometry_attribution`:

> Road geometry and names © OpenStreetMap contributors, ODbL 1.0

The licence is the Open Database License 1.0, https://opendatacommons.org/licenses/odbl/1-0/ (`geometry_licence`
and `geometry_licence_url` in `index.json`); see also https://www.openstreetmap.org/copyright.

So a feed is not under one single rule. Each incident says where its geometry comes from, in `geometry_origin`:

| `geometry_origin` | Geometry | What applies to it |
|---|---|---|
| `source` | the source's own (DiaLog's lines, a stretch or a point as the source gave it) | `source.licence`: attribution only |
| `openstreetmap` | a route computed on OpenStreetMap, or a point placed on it | ODbL 1.0: attribution and share-alike on that geometry |

If you keep or republish the `openstreetmap` geometry, the ODbL applies to it, share-alike included: a database
you derive from it and use publicly is under the ODbL too. The facts of an incident (what, when, the
restrictions) stay under `source.licence` in both cases. A consumer that wants attribution-only data keeps the
incidents whose `geometry_origin` is `source`, or drops the geometry and the `road` of the others.

This reading follows the OpenStreetMap Foundation's community guidelines (Substantial, Collective Database,
Geocoding), none of which deals with routed lines precisely. It is the publisher's understanding, not legal advice.

## This text

The documentation text (README.md, SPEC.md, DIRECTORY.md, this file) is under CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/), so that anyone may copy it, translate it and adapt it, crediting
"Road Incident Exchange" with a pointer to the original.

## The schemas, the examples and the check tool

The files under `schema/`, `examples/`, `tools/` and `.github/` are under the MIT licence:

```
MIT License

Copyright (c) 2026 Frédéric France

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

The examples are synthetic: no item in them describes a real incident or a real driver.

## The directory of feeds

`directory.json` is under CC0 1.0
(https://creativecommons.org/publicdomain/zero/1.0/): anyone may copy the list. That says nothing about the feeds it
lists, which keep their own licences.
