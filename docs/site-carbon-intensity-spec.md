# Site Carbon Intensity — Agent Spec

> Spec-driven instructions for an AI coding agent (e.g. Claude Code) working in this repository.
> Goal: for **each site** in our solution, look up the **carbon intensity of the grid electricity** at the site's location (Electricity Maps), and produce a **short, plain-language text** describing it, plus the numbers behind the text.
>
> Spec version: 1.0 · Created: 2026-12-05 · Owner: Axel Alm
> Companion to: `property-power-scan-spec.md` (same repo conventions apply).

---

## 0. How the agent must use this file

1. Read the whole file first.
2. Run **§1 Discovery**. **Existing files in the repo win over this spec** for formats (column names, date formats, language of texts, file names). This spec fills the gaps.
3. Implement §3–§8, run it on the sites, then pass the checks in §10 before reporting done.
4. Respect §9 (licence and terms) at all times.

Keywords: **MUST** = required, **SHOULD** = default unless the repo says otherwise, **MAY** = optional.

---

## 1. Discovery (run first)

| Look for | Typical paths | Use |
|---|---|---|
| Site list | `output/master*.{csv,xlsx}`, `data/sites*.{csv,json}`, a sheet named `Master` | Input rows. Key = `Link` (or a site id column if one exists). |
| Coordinates | Columns like `lat`, `lon`, `latitude`, `longitude` | If missing, geocode (§3). |
| Existing carbon columns | Any column containing `carbon`, `gCO2`, `CO₂`, `intensity`, `zone` | Reuse names and order exactly; do not add duplicates. |
| Existing text style | Any column with prose descriptions | Match tone, language (Swedish/English) and length. |
| Config / secrets | `config.yaml`, `.env`, secret manager | API key `ELECTRICITYMAPS_API_KEY`. Never hard-code or commit the key. |

Log what was found in `DISCOVERY.md` (or the run log).

---

## 2. Outputs (default contract — only if §1 found nothing)

Add these columns to the site table (after existing columns), and write `output/carbon_YYYY-MM-DD.csv` with `Link` + these columns:

| Column | Type | Rule |
|---|---|---|
| `Latitude` | float (WGS84) | From source or geocoding. |
| `Longitude` | float (WGS84) | From source or geocoding. |
| `Geocode quality` | text | `source`, `address`, `street`, `town`, `failed`. |
| `Grid zone` | text | Electricity Maps zone key, e.g. `SE-SE3`. |
| `Grid zone name` | text | Human name, e.g. `Sweden – SE3 (Stockholm)`. |
| `CI latest (gCO2eq/kWh)` | int | Latest value for the zone. |
| `CI latest time (UTC)` | ISO datetime | `datetime` of that value. |
| `CI 24h avg (gCO2eq/kWh)` | int | Mean of the last 24 h history. |
| `CI 24h min / max` | text | e.g. `18 / 41`. |
| `CI long-term avg (gCO2eq/kWh)` | int or blank | Rolling average from our own stored history (§6), or from the API if the plan allows past ranges. |
| `CI class` | text | From §5. |
| `CI estimated` | `yes` / `no` | From the API's `isEstimated` (if present). |
| `Carbon text (SV)` | text | §7. |
| `Carbon text (EN)` | text | §7. |
| `CI updated` | date | Run date. |

If the repo has only one text language, fill only that one.

---

## 3. Coordinates (geocoding)

- If a site already has coordinates, use them (`Geocode quality = source`).
- Otherwise geocode `Address + Town / area + ", Sweden"`:
  - SHOULD use the repo's configured geocoder. Defaults in order: Lantmäteriet (if licensed), then an open geocoder (e.g. Nominatim) with its usage policy respected (≤ 1 request/second, a proper User-Agent, cache results).
  - Fall back to street → town centroid; record the quality level.
- Cache in `state/geocode_cache.json` keyed by normalised address. Never geocode the same address twice.
- Coordinates MUST fall inside Sweden's bounding box (lat 55.0–69.2, lon 10.5–24.3), otherwise mark `failed`.

---

## 4. Zone lookup

Preferred: **offline**, no API cost, no coordinates sent to a third party.

1. Use Electricity Maps' open-source zone mapper: `https://github.com/electricitymaps/zone-finder` (point-in-polygon of coordinates → zone key). Pin the version/commit in the repo.
2. Fallback: API `GET https://api.electricitymaps.com/v3/zone?lat=<lat>&lon=<lon>` with header `auth-token: <key>`.
3. Sanity rule for Sweden: zone MUST be one of `SE-SE1`, `SE-SE2`, `SE-SE3`, `SE-SE4`. If a Swedish site maps elsewhere, flag it for review.

Zone names (default display):

| Key | Name |
|---|---|
| `SE-SE1` | Sweden – SE1 (Luleå) |
| `SE-SE2` | Sweden – SE2 (Sundsvall) |
| `SE-SE3` | Sweden – SE3 (Stockholm) |
| `SE-SE4` | Sweden – SE4 (Malmö) |

---

## 5. Carbon intensity data

Base URL: `https://api.electricitymaps.com/v3` · Auth header: `auth-token: <ELECTRICITYMAPS_API_KEY>`.
Call **per zone, not per site** (Sweden = at most 4 calls per run), then join to sites by zone.

| Purpose | Endpoint | Notes |
|---|---|---|
| Latest value | `GET /carbon-intensity/latest?zone=SE-SE3` | Available on the free tier. |
| Last 24 h | `GET /carbon-intensity/history?zone=SE-SE3` | Available on the free tier; hourly points. |
| Longer periods / finer granularity (e.g. 15-minute, as on `app.electricitymaps.com/map/fifteen_minutes`) | `past`, `past-range`, or a granularity parameter | **Commercial plans only.** Check the current API reference for exact parameter names before using; do not guess. |

Expected response fields (verify against the live docs and adapt): `zone`, `carbonIntensity` (gCO2eq/kWh), `datetime`, `updatedAt`, `isEstimated`, `emissionFactorType`.

Rules:
- MUST store raw responses in `state/ci_raw/<zone>/<timestamp>.json` (audit trail).
- MUST use the **lifecycle** emission factors unless the repo config says `direct` (record which in the run log, and keep it consistent across runs).
- Retry with back-off on 429/5xx (max 3 tries). On failure, keep the last good value and set a `stale` note in the run log; never write fake numbers.

### 5.1 Classification (`CI class`)

Bands on gCO2eq/kWh, applied to the **long-term average** if available, else the 24 h average, else latest. Bands live in `config/carbon.yaml` so they can be tuned.

| Class | Range | SV label | EN label |
|---|---|---|---|
| A | < 50 | Mycket låg | Very low |
| B | 50–149 | Låg | Low |
| C | 150–299 | Måttlig | Moderate |
| D | 300–499 | Hög | High |
| E | ≥ 500 | Mycket hög | Very high |

Map colours (for any map/UI layer): A `#1a9850`, B `#91cf60`, C `#fee08b`, D `#fc8d59`, E `#d73027`.

Note: Swedish zones are usually in class A, so differences between Swedish sites mostly show up as **zone (SE1–SE4)** and in the exact number, not in the class. The text (§7) therefore always states the number and the zone.

---

## 6. Long-term average (own history)

Because the free tier only gives the last 24 h:

- Each run appends the 24 h history per zone to `state/ci_history/<zone>.csv` (`datetime, carbonIntensity, isEstimated`), de-duplicated on `datetime`.
- `CI long-term avg` = mean over the last 365 days of stored data; if fewer than 30 days are stored, leave blank and use the 24 h average in texts with the wording "the last 24 hours".
- On a commercial plan, the agent MAY backfill with `past-range` once, then keep appending.

---

## 7. Text generation

Each site gets one or two sentences. Texts MUST be generated from templates (no free-form LLM wording at runtime), so they are consistent, auditable and translatable. Numbers are rounded to whole grams. Use a Swedish decimal comma in SV texts if decimals ever appear.

### 7.1 Templates

Pick the first template whose data is available.

**T1 – long-term average available**

- SV: `Elen i elområde {zone_short} ({zone_city}) har en klimatintensitet på i snitt {ci_lt} g CO₂e/kWh under det senaste året – {class_label_sv_lower} jämfört med europeiska nivåer. Senast uppmätt: {ci_latest} g CO₂e/kWh ({latest_local_time}).`
- EN: `Electricity in bidding zone {zone_short} ({zone_city}) has averaged {ci_lt} gCO₂e/kWh over the past year – {class_label_en_lower} by European standards. Latest reading: {ci_latest} gCO₂e/kWh ({latest_local_time}).`

**T2 – only 24 h data**

- SV: `Elen i elområde {zone_short} ({zone_city}) har haft en klimatintensitet på i snitt {ci_24h} g CO₂e/kWh det senaste dygnet (mellan {ci_min} och {ci_max}) – {class_label_sv_lower}.`
- EN: `Electricity in bidding zone {zone_short} ({zone_city}) averaged {ci_24h} gCO₂e/kWh over the last 24 hours (range {ci_min}–{ci_max}) – {class_label_en_lower}.`

**T3 – only latest**

- SV: `Senast uppmätta klimatintensitet för elen i elområde {zone_short} är {ci_latest} g CO₂e/kWh ({class_label_sv_lower}).`
- EN: `The latest carbon intensity of electricity in bidding zone {zone_short} is {ci_latest} gCO₂e/kWh ({class_label_en_lower}).`

**T0 – no data**

- SV: `Klimatintensitet saknas för denna plats just nu.`
- EN: `Carbon intensity is not available for this site right now.`

Optional suffixes (append when true):
- Estimated data: SV ` (uppskattat värde)` / EN ` (estimated)`.
- Comparison between zones, if the site list spans several zones: SV ` Det är {diff} g lägre/högre än snittet för elområde {other_zone}.` / EN ` That is {diff} g lower/higher than the average for zone {other_zone}.`
- Attribution (see §9): SV ` Källa: Electricity Maps.` / EN ` Source: Electricity Maps.`

Placeholders: `{zone_short}` = `SE3`; `{zone_city}` from §4; `{latest_local_time}` = Europe/Stockholm, format `YYYY-MM-DD HH:MM`.

### 7.2 Examples (illustrative values only)

- SV (T2): "Elen i elområde SE3 (Stockholm) har haft en klimatintensitet på i snitt 27 g CO₂e/kWh det senaste dygnet (mellan 19 och 38) – mycket låg. Källa: Electricity Maps."
- EN (T1): "Electricity in bidding zone SE4 (Malmö) has averaged 46 gCO₂e/kWh over the past year – very low by European standards. Latest reading: 61 gCO₂e/kWh (2026-12-05 12:15). Source: Electricity Maps."

---

## 8. Architecture

```
config/carbon.yaml        # bands, colours, templates, emission factor type, zone names
src/carbon/
  geocode.py              # §3, with cache
  zones.py                # §4 (zone-finder first, API fallback)
  fetch.py                # §5 per-zone API calls, raw storage, retries
  history.py              # §6
  classify.py             # §5.1
  texts.py                # §7 template rendering
  run.py                  # CLI: python -m src.carbon.run [--sites path] [--dry-run]
state/geocode_cache.json
state/ci_raw/ · state/ci_history/
output/carbon_YYYY-MM-DD.csv
```

- Run SHOULD be scheduled after the daily property scan, so new sites get carbon data the same morning.
- The step MUST be idempotent: re-running on the same day overwrites that day's output, never duplicates history rows.
- If the property spec's Master file exists, write the new columns into it (respecting §1) and also produce the standalone CSV.

---

## 9. Licence, terms and attribution (MUST)

- The Electricity Maps **free tier is for personal, non-commercial use only**, with latest + last-24h data. Use in a company product or internal business process requires a **commercial** licence. The 14-day trial is for evaluation and must not feed anything shown to customers or the public.
- Read `config/carbon.yaml: licence.plan` (`free`, `trial`, `commercial`). If not `commercial`, the agent MUST:
  - mark outputs `internal evaluation – not for publication` in the run log, and
  - not write carbon texts into any customer-facing file or public sheet.
- Add the attribution suffix (§7.1) wherever texts are shown, unless the licence says otherwise.
- Do not scrape the Electricity Maps web app (`app.electricitymaps.com`); use the API only.
- Store the API key in env/secrets only.

---

## 10. Acceptance checks

1. Every site has `Grid zone` or a logged reason why not (`Geocode quality = failed`).
2. All Swedish sites map to `SE-SE1…SE-SE4`; spot-check 5 sites against a map.
3. Number of API calls per run ≤ number of distinct zones × endpoints used (no per-site calls).
4. Each text matches exactly one template and every number in the text equals the numbers in the columns.
5. Unit tests:
   - Classification: 49 → A, 50 → B, 299 → C, 300 → D, 500 → E.
   - Text: zone `SE-SE3`, 24 h avg 27, min 19, max 38, no long-term avg → T2 SV text exactly as in §7.2 (minus attribution if disabled).
   - Missing API data → T0 text, no numbers written.
   - `isEstimated = true` → estimated suffix present.
   - Coordinates outside Sweden → `failed`, no zone call.
6. History file has no duplicate timestamps after two runs on the same day.
7. Run log states: plan type, emission factor type, number of sites, zones used, stale zones (if any).

---

## 11. Run summary (reported after each run)

- Sites processed / geocoded / failed.
- Per zone: latest, 24 h avg, long-term avg (if any), class.
- Number of sites per zone and per class.
- Any stale data, estimated values, or licence warnings.
