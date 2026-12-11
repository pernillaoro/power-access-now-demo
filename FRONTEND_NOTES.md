# Frontend notes: what the backend provides

Step 1 of the Nätkollen UI brief: what the backend in this repo offers, and
what the UI needs that it doesn't have.

**Summary:** the backend in this repo is **EnergyAds**. It ranks 13 Stockholm
districts by household energy need per person. The Nätkollen brief needs
**grid substations ranked by connection capacity for a new installation of P MW**.
None of the data or endpoints that brief relies on exist here yet.

## Base URL

- Local: `http://127.0.0.1:8000`. In development, Vite passes `/api` through to it.
- Production: `http://66.201.7.61`. The API and the built frontend are served from the same address.
- OpenAPI docs: `/docs` and `/openapi.json`.
- CORS: **no CORS headers**. This works today only because the frontend is served
  from the same address as the API, or through the Vite proxy in development. A
  frontend on a different address, set with `VITE_API_URL`, would need
  `CORSMiddleware` added to `backend/app/main.py`.

## Endpoints

| Method | Path | Parameters | Returns |
|---|---|---|---|
| GET | `/api/health` | – | `{"status":"ok"}` |
| GET | `/api/periods` | – | `["2026-01-01", …]`: months that have data |
| GET | `/api/areas` | `period?` | GeoJSON FeatureCollection of district polygons, with `AreaMetrics` as properties |
| GET | `/api/areas/{code}` | `period?` | `AreaMetrics` |
| GET | `/api/areas/{code}/readings` | – | `[{period, consumption_kwh, production_kwh, source}]` |
| GET | `/api/stats/ranking` | `period?`, `limit` (1–100, default 5) | `AreaMetrics[]`, highest need first |
| POST | `/api/readings` | body `{area_code, period, consumption_kwh, production_kwh?, source?}` | the saved reading |

Example `AreaMetrics`:

```json
{"code":"sodermalm","name":"Södermalm","population":132000,"period":"2026-12-01",
 "consumption_kwh":135913870.0,"production_kwh":0.0,"net_demand_kwh":135913870.0,
 "net_demand_per_capita_kwh":1029.65,"need_score":100.0}
```

All energy figures are synthetic sample data. The district shapes are
placeholder hexagons.

## What the Nätkollen UI needs and the backend lacks

| UI needs | Backend today |
|---|---|
| Substations with location, spare MW per category, voltage | Not available. Only districts exist. |
| Ranking for a given installation size P (1–50 MW) and weight w (0–1) | Not available. The ranking takes only `period` and `limit`. |
| Cases: constant load, solar park, wind park | Not available |
| Years to connection, benefit, headroom after P, uncertainty label | Not available |
| Explanation text per substation | Not available |
| "Fits P" flag, and a count of how many substations fit | Not available |
| Local grid areas with a total score | Partly: there are district polygons with a need score, but it isn't a grid score |
| Power lines by voltage | Not available. The frontend would need a static GeoJSON. |
| Wind turbines and generation | Not available |
| "Data as of" date | Partly: the latest value in `/api/periods` could serve, but there is no dedicated field |

## Redesign around site power (2026-12-05)

The UI now serves the project's purpose: finding sites where a new user can get
power. It replaces the district need-score screens, whose data was synthetic.

| Need (site power brief) | Built as |
|---|---|
| Main ranking: ≥ 1 full 100 kW block, sorted by exact kW | "Ranking" view; numbered list and map labels for the top 5 |
| Separate "Needs verification" view | Its own view; opens by default while nothing can be ranked |
| Expansion filter across all categories | "Expansion mentioned" checkbox; cyan ring on the map |
| Evidence sentence | Quoted in the site card, plus every power statement found |
| Blocks today vs after expansion | Filled vs outlined squares in the site card |

**Connection priority** (filter, and the default map colour) follows
`docs/Connection size prioritisation rule amperes vs kW MW.docx`:
1. Normalise every size to kW: MW × 1,000; kW as is; amperes as √3 × U × I × cos φ
   with U = 400 V and cos φ = 0.95 assumed (listings rarely give a voltage). The card
   shows the calculation and the assumption.
2. Priority from that kW only: 1 at ≥ 500 kW, 2 at 50–500 kW, 3 below; "No figure"
   when no size is given. The thresholds are the document's placeholders and live in
   `frontend/src/lib/sites.ts` (`PRIORITY_1_MIN_KW`, `PRIORITY_2_MIN_KW`). Both sit
   between standard fuse sizes (a test checks none is within 5 %).

The kW used is the first of: kW free today, connection kW, fuse converted. Priority
never changes the category or the block count.

**Power and size sliders** (web-shop style, two handles, fixed steps, bars = sites
per step in the current view): power steps 0 / 100 / 250 / 500 kW / 1 / 2.5 / 5 / 10 /
50 MW+, on the normalised kW; size steps 0 / 500 / 1k / 2.5k / 5k / 10k / 25k / 50k /
100k m²+, matching any overlap with a site's m² range. Moving the power slider hides
sites with no figure.

Uniform power figures (`powerFigures` in lib/sites.ts): every list row, map tooltip and
card shows the same two figures, power in kW (MW × 1,000, never "MW") and current in A
at 400 V. The figure the listing states is shown as written; the other is converted with
√3 × 400 V × I × 0.95 (or its inverse) and marked "≈". The card shows the formula in the
direction used, the status (free today stated / free today, team's judgement / connection
size, free capacity not confirmed) and the priority. Size is only in the card.

Category colours (switch "Map colour" to Category): green = available now, pink = needs verification, grey = below 100 kW
(kept clear of the old viridis scale). Dot size follows the stated power on a log
scale; fuses are converted at ≈ 0.69 kW/A only for dot size and sort order, never
for blocks.

## Earlier decision (2026-12-04)

The Nätkollen backend wasn't available, so the "grid control room" design was
applied to the **existing EnergyAds data** with no backend logic changes:

| Brief | Built as |
|---|---|
| Case selector (load / solar / wind) | Month slider (the only dimension the data has) |
| P slider + "214 of 1,233 fit at 5 MW" | Need-score threshold slider + "7 of 13 districts score ≥ 40". Districts and rows below it turn grey. |
| Local grid areas by total score | District polygons by need score (viridis) |
| Substations sized by spare MW, top 10 outlined | District centre dots sized by energy use; top 5 outlined and labelled |
| Power lines, generation | Layers with empty data and disabled toggles: hooks `POWER_LINES` and `GENERATION` in `frontend/src/components/MapView.tsx` |
| Uncertainty (faded) | Not shown: the data has no uncertainty field |
| Explanation text | A fixed sentence explaining the score |
| Attribution (Vattenfall, Länsstyrelsen, Svenska kraftnät) | Only OpenStreetMap and CARTO, because no data from the others is used |

**Assumptions**
- Ranks are computed in the browser from `/api/areas`, so the ranking endpoint isn't needed.
- "Data as of" is the latest month in `/api/periods`.
- Viridis is the colour-blind-safe sequential scale. The accent colour is electric cyan `#00e0ff`.

**Backend change made:** opt-in CORS via `CORS_ORIGINS`, off by default.

**Worth adding to the backend later**
- A `data_as_of` / last-updated field.
- Real district boundaries; the current ones are placeholder hexagons that overlap.
- Uncertainty or data-quality per area, if the UI should fade uncertain areas.
- Power line and generation data, as GeoJSON endpoints or static files.
