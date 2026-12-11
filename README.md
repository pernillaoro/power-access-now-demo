> **Power Access Now – demo copy.** This repo is Pernilla Orö's own copy of the team's solution from the Norrsken Fixathon (December 2026), originally built in the team repo `EnergyAds`. It's used to try out interface improvements for a demo. Credit for the original solution goes to the whole hackathon team.

# EnergyAds

Find the parts of Stockholm where energy is needed most, so supply and
efficiency work can go where it counts.

The app has two parts:

1. **Map**: a dark "grid control room" UI (React + TypeScript + Vite, MapLibre
   with the CARTO Dark Matter basemap, deck.gl layers, Tailwind). Each district is
   coloured by its *need score*.
2. **Database**: areas (with boundaries) and their energy readings over time,
   served by a FastAPI backend.

> ⚠️ The area shapes and energy numbers in this repo are **placeholders**: the shapes
> are rough hexagons around each district, and the readings are random sample data.
> See [docs/data-sources.md](docs/data-sources.md) for where to get real data.

## Quick start

Requires Python 3.11+ and Node.js 22+.

```bash
make install   # Python venv + npm packages
make seed      # create the SQLite database and load sample data
make run       # API on http://127.0.0.1:8000  (API docs at /docs)
make dev       # in a second terminal: map on http://localhost:5173 (hot reload)
make test      # backend tests, frontend tests and lint
```

`make dev` passes `/api` calls through to the API on port 8000. To serve
everything from the API alone, build the map once with `make frontend` and
open http://127.0.0.1:8000.

## Frontend

**Run:** `make run` (API, port 8000) and `make dev` (UI, port 5173, hot reload).
**Build:** `make frontend` (or `cd frontend && npm run build`) writes a static
site to `frontend/dist/`. FastAPI serves it at `/`, and the Docker image builds it
automatically.

**What it shows:** listed sites across Sweden, ranked by how many full 100 kW
blocks a new user can draw today (the site power brief). Three views: **Ranking**
(≥ 1 block, highest exact kW first), **Needs verification** (connection, fuse or
transformer only) and **All**. Sliders for **power** (kW; amperes converted at 400 V) and **size** (m²), with
a bar chart of sites per step. Filters: connection priority (1 ≥ 500 kW, 2 = 50–500 kW, 3 < 50 kW, after converting
amperes to kW at 400 V, cos φ 0.95; see FRONTEND_NOTES.md), expansion mentioned,
industrial types,
place/landlord search, and synthetic examples (off by default). List rows, tooltips and cards all
show the same two figures, power (kW) and current (A at 400 V), the stated one as written
and the converted one marked "≈"; clicking a site opens a card with the size and with blocks today and after expansion, size, landlord, the sentence
from the listing that supports the figure, and a link to the listing.

**How it talks to the backend:** `GET /api/sites/geojson` for the map and lists
(filtered and ranked in the browser; the data is small), `GET /api/sites/{id}` for
the card's evidence, and `GET /api/sites/stats` for the "as of" date. The district
endpoints (`/api/areas`, `/api/periods`) are still in the API but not used by the UI.

| Env var | Where | Default | Purpose |
|---|---|---|---|
| `VITE_API_URL` | frontend, at build time | empty | API address. Empty means the same address as the UI: the Vite proxy in dev, FastAPI in production. |
| `CORS_ORIGINS` | backend | empty | Comma-separated origins allowed to call the API from elsewhere. Only needed if `VITE_API_URL` points at another address. |

If the API is down, the map still shows and a banner offers to retry.

## Hosting

The app is hosted on a Nebius Compute VM with Docker Compose (Caddy + FastAPI +
PostgreSQL). See [docs/deploy-nebius.md](docs/deploy-nebius.md). Short version:

```bash
deploy/deploy.sh <username>@<server-ip>
```

## Layout

```
backend/
  app/
    main.py          FastAPI app; also serves frontend/dist
    models.py        tables: areas, energy_readings
    scoring.py       how the need score is worked out  ← change the method here
    power/           site power: classifier.py (rules), ingest.py (load listings), schemas.py
    services.py      queries shared by routes
    routers/         API endpoints
    seed.py          loads areas + sample readings
  tests/
frontend/            React + TypeScript + Vite app
  src/App.tsx        loads data; holds month, threshold, selection
  src/components/    MapView (deck.gl), ControlPanel, RankingPanel, DetailCard, Legend
  src/lib/           API client, colour scale, formatting, MapLibre setup
data/                area boundaries (GeoJSON)
deploy/              Caddyfile and deploy script for the server
scraping/            listing scrapers (Lokalguiden, Verksamhetslokaler) and power_rank.py (CSV view)
docs/                data sources, hosting guide, site-power schema
```

## Data model

| Table | Columns |
|---|---|
| `areas` | `code` (e.g. `sodermalm`), `name`, `population`, `geometry` (GeoJSON, WGS84) |
| `energy_readings` | `area_id`, `period` (first day of month), `consumption_kwh`, `production_kwh`, `source` |

One area can have readings from several sources for the same month. The totals add them up.

## API

| Method | Path | Returns |
|---|---|---|
| GET | `/api/areas?period=YYYY-MM-01` | GeoJSON of all areas with metrics (latest month by default) |
| GET | `/api/areas/{code}` | Metrics for one area |
| GET | `/api/areas/{code}/readings` | All readings for one area |
| GET | `/api/stats/ranking?limit=5` | Areas with the highest need first |
| GET | `/api/periods` | Months that have data |
| POST | `/api/readings` | Add or replace a reading |

### Sites by available power

Ranks listed sites by how many full 100 kW blocks a new user can draw today,
according to the listing text. Rules, schema and data sources:
[docs/site-power-schema.md](docs/site-power-schema.md).

| Method | Path | Returns |
|---|---|---|
| GET | `/api/sites/ranking` | Sites with ≥ 1 block available today, highest exact kW first, with `rank` |
| GET | `/api/sites/needs-verification` | Sites that mention a connection, transformer, fuse or unspecified/future capacity only |
| GET | `/api/sites?category=&min_kw=` | All sites with a power signal, any category |
| GET | `/api/sites/geojson?category=` | The same as points for the map |
| GET | `/api/sites/{id}` | One site with its listings and every power statement found (the evidence) |
| GET | `/api/sites/stats` | Counts per category, expansion count, "as of" time, all stored sites, and sites per data task |
| GET | `/api/carbon/zones` | Carbon intensity per grid zone. Public for ENTSO-E figures; Electricity Maps figures need `ADMIN_TOKEN` unless the plan is commercial. |
| GET | `/api/worklist?task=&missing=&format=` | Every stored site that still needs data work (`task` = verify, complete or extrapolate; `missing` = e.g. coordinates). `format=csv` downloads it. |
| POST | `/api/listings` | Add/update listings (body: list of `{url, text, address, city, …}`). Needs `ADMIN_TOKEN`. |
| PATCH | `/api/sites/{id}/verification` | Record a confirmed kW and note. Needs `ADMIN_TOKEN`. |

Each site has `lat`/`lon` (from the listing; `geo_precision` is set when they were
geocoded instead), `size_min_m2`/`size_max_m2`, and, for curated data, `area_name`,
`landlord`, `published_on`, an English `summary` of the power statement and a
reviewer's `note`.

The list endpoints share these filters: `expansion` (true/false), `industrial_only`,
`city`, `include_sample` (default true), `limit`, `offset`. Responses are
`{total, items}`.

Write endpoints need `Authorization: Bearer <ADMIN_TOKEN>`. With no token set on
the server, they're disabled.

Load listings into the database:

```bash
make scrape                                                        # Lokalguiden → scraping/.cache_lokaler
cd backend && ../.venv/bin/python -m app.power.ingest --cache ../scraping/.cache_lokaler
../.venv/bin/python -m app.power.ingest --reclassify               # after changing the rules
```

`data/lokalguiden_high_power_en.csv` holds 18 **real** Lokalguiden listings that
state high power (from the team's sheet, `data/raw/lokalguiden_high_power_sv.csv`),
translated to English, with each listing's own coordinates, URL and full Swedish text
(the classifier reads Swedish). `python -m app.seed` loads it on every run, so it
reaches the server with each deploy; it skips listings that haven't changed. If the
rules' `EXTRACTOR_VERSION` changes, the seed reclassifies everything. The team counts the installed connection of a vacant unit as
available today (`counts_as_available` column; fuses converted at 400 V, cos φ 0.95),
so most of these sites are in the ranking; the exceptions stay in "needs
verification" with the reason in their note.

`data/objektvision_high_power_en.csv` holds 19 more high-power sites from the
team's Objektvision sheet (`data/raw/objektvision_high_power_en.csv`; the 9 rows
also on Lokalguiden are skipped). Objektvision shows a bot check to scripts, so its
pages weren't fetched: the text is the sheet's power description (the rules read
English too), and the coordinates come from OpenStreetMap (`geo_precision` is
`address`, `street` or `area`). The URLs are `sheet:objektvision-high-power/<no>`
because the sheet lost the links.

`data/master_listings.csv` holds the team's **master sheet** (`docs/Lediga lokaler
med mycket el – Lokalguiden.xlsx`, tab "Master": 5,771 listings from Objektvision,
Lokalguiden and 15 landlords' and brokers' sites), normalised by
`python -m app.power.master_sheet <xlsx> --geocode`. Each row becomes a listing with
the sheet's power excerpt as its text; the sheet's own kW reading and flags are kept
beside it (`sheet_kw`, `sheet_stated`, `power_flags`). Links already in a curated file
are skipped; rows at the same address as a curated site join it. Only rows with a
power figure or flag were geocoded (cache: `data/geocode_cache.json`); the rest are
stored without coordinates. Rows with no power signal don't appear in the power
lists or on the map: they wait in the work list.

Every site carries `todo` (the data work it still needs), `missing` (empty fields)
and `todo_note` (why), worked out by `backend/app/power/todo.py`:
**verify** (free capacity unknown, figure only from the sheet, sheet and text
disagree, or a curator's "Check:"), **complete** (no coordinates, street address,
town or size) and **extrapolate** (no power figure: a candidate for an estimate from
size and type). The listing text wins over the sheet; the sheet's figure is used only
when the text yields none.

### Grid carbon intensity

Each site gets its Electricity Maps bidding zone (`grid_zone`, SE-SE1 … SE-SE4) offline from
its coordinates (`data/grid_zones_se.geojson`, from Electricity Maps' MIT zone-finder); the
seed does this on every start. `python -m app.carbon.run` then fetches the zones' carbon
intensity (latest and last 24 h, one call per zone, never per site), keeps the hourly
history for a long-term average, and writes `output/carbon_YYYY-MM-DD.csv` with the
spec's columns and Swedish and English texts. Spec: [docs/site-carbon-intensity-spec.md](docs/site-carbon-intensity-spec.md);
how it fits this repo: [docs/carbon-discovery.md](docs/carbon-discovery.md).

Two sources:

- **ENTSO-E** (`ENTSOE_TOKEN`, preferred): one token covers all four zones. The runner
  fetches each zone's actual generation per production type (A75) and computes
  `Σ MW × lifecycle factor / Σ MW` per hour ([app/carbon/entsoe.py](backend/app/carbon/entsoe.py)).
  This is the intensity of what the zone produces, ignoring imports. Shown publicly, credited
  "Source: ENTSO-E, own calculation."
- **Electricity Maps** (`ELECTRICITYMAPS_API_KEYS`): one key per zone on free accounts.
  Unless `ELECTRICITYMAPS_PLAN=commercial`, its figures stay internal (spec §9).

Every site card shows a carbon indicator: the class (A–E) and gCO₂e/kWh of its zone, or
"not measured yet" for the zone, or "unknown" when the site has no coordinates. There is
no carbon map layer. History is kept apart per source, so averages never mix them. Run
it daily, e.g. on the server: `docker compose exec api python -m app.carbon.run`
(`--check-access` tests the token or keys).

`data/sample_listings.csv` holds 14 **synthetic** listings (fake `Exempelvägen`
addresses, `example.invalid` URLs) covering every category, so the UI has
something to show. They're loaded by `make seed`, and `include_sample=false`
hides them.

## News signals (the news agent)

`app/news` finds places where grid capacity may free up soon: closures, bankruptcies,
layoffs and industrial property sales reported in the news. It follows
[docs/news-sources.md](docs/news-sources.md) (first written by Pernilla Orö as
`scraping/news_signals.py`):

1. A Tavily news search per search phrase (11 a day; returns the article text), or Google
   News RSS without `TAVILY_API_KEY` (headlines only); SVT's business feed and its 21
   regional feeds; plus any `--rss` feeds. If Tavily fails the run carries on with the feeds.
2. Groups the same story across outlets, then a keyword filter drops data centres and expansions.
3. Skips stories judged in an earlier run (table `news_articles`), so each story reaches the model once.
4. Reads the article where `robots.txt` allows it; Google News links often can't be followed
   without a browser, so then only the headline is sent.
5. Claude Haiku extracts one signal or nothing. Figures (`amps`, `mw`, `area_m2`) that don't
   appear in the article are dropped.
6. Places it: a stored site's town first, else Nominatim; adds the grid zone, and links a
   stored site with the same landlord and town.
7. Merges with the same company and place within 14 days, scores 0–100, stores in `news_signals`.

```bash
export ANTHROPIC_API_KEY=...
make news                              # all of Sweden
make news PLACE="Sundsvall Örnsköldsvik"
cd backend && python -m app.news.run --no-llm   # no key: list the candidate stories only
```

Output: the `news_signals` table and `output/news_signals_YYYY-MM-DD.csv`, highest score
first. Signals are leads, not verified power: `review` is `new` until someone checks one.
They are not shown on the map yet.

## Listing scan (powerscan)

[powerscan/](powerscan/README.md) (by Nora Attby) scans the listing portals and landlord
sites every day for premises likely to have a large connection, with state between runs
(first seen, removed after 3 missed runs). Its `master_latest.csv` has the same columns
as the team's master sheet, so `app.power.powerscan_import` loads it through the sheet's
normaliser (corrections, towns, joining curated sites), with the full listing text from
powerscan's state, geocodes new rows with a power signal, reclassifies, assigns grid zones.

```bash
make listings                         # all sources (hours), then load; needs POWERSCAN_CONTACT
make listings SOURCES=lokalguiden,newsec
cd backend && python -m app.power.powerscan_import --no-geocode   # load the last run only
```

## Bankruptcies (Bolagsverket)

The scraper in [scraping/bankrupcyScraper/](scraping/bankrupcyScraper/) (by Nora Attby) reads
Bolagsverket's open bulk file for recent bankruptcies and liquidations, scores each company's
physical footprint from its annual report, and grades whether it had property the estate
will sell or vacate. `app.news.bankruptcies` loads its newest output as news signals
(origin `bolagsverket`): companies with a medium or large footprint or with property,
residential property left out. The pin is the property when the scraper found it, the
registered address when that is a plain company address (flagged), else the town centre
(flagged); c/o names are never stored. A bankruptcy and a news story about the same
company merge into one signal.

```bash
cd backend && python -m app.news.bankruptcies           # load the newest output
cd backend && python -m app.news.bankruptcies --fetch   # rerun the scraper if Bolagsverket has a new file
```

Bolagsverket publishes the file about weekly; `--fetch` checks its date with a HEAD request
and only then downloads it (~250 MB, plus SCB's ~70 MB company file) and reruns the chain.

## Schedule

On the server a systemd timer (`deploy/energyads-daily.timer`, installed by `deploy.sh`)
runs [deploy/daily.sh](deploy/daily.sh) at 06:00 Stockholm time:

1. the news agent (minutes),
2. bankruptcies: rerun the scraper when Bolagsverket has a new weekly file, then load,
3. the carbon update (seconds),
4. the listing scan and its import (hours), only when `POWERSCAN_CONTACT` is set.

Logs: `journalctl -u energyads-daily`. Run now: `sudo systemctl start energyads-daily`, or
one step: `deploy/daily.sh news|bankruptcies|carbon|listings`. powerscan's state, output and geocode
cache are Docker volumes, so they survive redeploys.

## Need score

For each area and month: `(consumption − local production) / population`, scaled
so the lowest area in the city is 0 and the highest is 100. This is a starting
point. Things to add later include heating type, building age, weather
normalisation and grid capacity. Edit [backend/app/scoring.py](backend/app/scoring.py).
