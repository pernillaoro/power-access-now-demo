# Carbon intensity: discovery log

Spec: [site-carbon-intensity-spec.md](site-carbon-intensity-spec.md) §1. Found on 2026-12-05,
and how the implementation follows the repo where it differs from the spec's defaults.

| Looked for | Found | Decision |
|---|---|---|
| Site list | The `sites` table (PostgreSQL in production), fed by `data/*.csv`; the team's master sheet as `data/master_listings.csv`. No `output/master*`. | Sites are read from the database. `output/carbon_YYYY-MM-DD.csv` has one row per listing, keyed by `Link`, as the spec asks. |
| Coordinates | `sites.lat` / `sites.lon`, with `geo_precision` (`null` = from the listing, else `address`, `street`, `area`). | Reused. The CSV's `Geocode quality` is `source` for listing coordinates, else the stored precision, `failed` without a zone. Geocoding is `app.power.master_sheet` (Nominatim, 1 request/s, cached in `data/geocode_cache.json`, results outside Sweden's bounding box rejected). |
| Existing carbon columns | None. | New: `sites.grid_zone`; tables `carbon_raw`, `carbon_history`, `zone_carbon`. |
| Text style | English UI and API texts; Swedish listing text; a few curated `summary_sv`. | Both languages from the spec's templates; the UI shows English. |
| Config / secrets | Environment variables (`app/config.py`, `.env` on the server; no YAML). | `app/carbon/settings.py` holds bands, colours, zone names; the key, plan, emission factor and API URL come from the environment (`.env.example`). |
| State files (`state/…`) | The app runs in a container with a database. | Raw responses and history are database tables instead of `state/ci_raw/` and `state/ci_history/`: same content, survives redeploys. |

## Zone lookup

Offline, with the Swedish zone shapes from Electricity Maps'
[zone-finder](https://github.com/electricitymaps/zone-finder) (MIT), pinned at commit
`a0c96f10e687e42eb3f4c36a663753a298e87922`, copied to `data/grid_zones_se.geojson`.
Point in polygon; a point within 50 km of a zone (simplified coastline) gets the nearest
zone, as zone-finder does. No API fallback is implemented: no coordinates leave the server.

## Open points

- **Source**: ENTSO-E added as a second source (`ENTSOE_TOKEN`), computed from generation per
  production type with IPCC AR5 lifecycle medians (`FACTORS` in app/carbon/entsoe.py).
  Production-based: imports are ignored, so SE4 reads lower than Electricity Maps'
  consumption-based figure. ENTSO-E's terms allow reuse with the source named; check
  them again before a commercial launch.
- **API key**: Electricity Maps key covers SE4 Home Assistant only; no usable key yet.
- **Plan and terms**: the free access is a personal sign-up and the API docs were not
  reachable (HTTP 403) when checked. Until `ELECTRICITYMAPS_PLAN=commercial`, figures are
  internal only (spec §9).
- **API version**: the spec names v3; newer Electricity Maps docs show v4 paths. The base
  URL is configurable; check the response fields against the live docs once a key exists.
- **Zone comparison suffix** (spec §7.1, optional): not implemented.
- **Map layer by class**: not added on purpose: the indicator is on every site card instead.
