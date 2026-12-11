# Site power: data sources and schema

Goal: rank listed sites (industrial, workshop, warehouse, logistics, industrial
land; for rent or sale) by how many full **100 kW blocks** a new user can draw
today, according to the listing. Expansion is tracked separately. Version 1
uses listing text only; grid data comes later for larger sites.

## 1. Data we already have (in this repo)

| What | Where | Contents | Use |
|---|---|---|---|
| Listing scrapers | `scraping/scrape_lokalguiden.py`, `scrape_verksamhetslokaler.py`, `common.py` | URL, address, city, property types, size (m²), lat/lon, full listing text (in the page cache `scraping/.cache_lokaler/`), electricity keywords. Duplicate listings of the same site are merged. | Source of listings and text. Lokalguiden works; Verksamhetslokaler is not working yet. |
| High-power sample (real) | `data/lokalguiden_high_power_en.csv` (Swedish original: `data/raw/lokalguiden_high_power_sv.csv`) | 18 Lokalguiden listings picked by hand for high power: address, area, coordinates from the listing, size, landlord, publication date, English summary and assessment, full listing text. | Loaded by the seed; shows on the map |
| Objektvision high-power sheet | `data/objektvision_high_power_en.csv` (original: `data/raw/objektvision_high_power_en.csv`) | 19 sites not on Lokalguiden: address, area, size, English power description and assessment. Coordinates from OpenStreetMap; no listing text or links (Objektvision blocks scripts with a bot check). | Loaded by the seed |
| Master sheet | `data/master_listings.csv` (original: `docs/Lediga lokaler med mycket el – Lokalguiden.xlsx`, tab "Master"; normaliser: `backend/app/power/master_sheet.py`) | 5,771 listings from 18 sources (coverage per source on the sheet's "Coverage" tab): link, address, town, size, rent/buy, publication date, and for 126 a power excerpt with the sheet's normalised kW, for 189 power flags. Coordinates only for rows with a power signal (OpenStreetMap). | Loaded by the seed; rows without power go to the data work list (`/api/worklist`) |
| Örnsköldsvik sample | `scraping/ornskoldsvik.csv` / `.json` | 28 prospects with keywords. **The text is not saved**, so they can't be classified from this file alone. | Test sample |
| Power classifier | `backend/app/power/classifier.py` (CSV view: `scraping/power_rank.py`) | Extracts power statements with the sentence, classifies sites, computes blocks, flags expansion. | Ranking (this document) |
| Stockholm districts | `data/stockholm_districts.geojson` | 13 placeholder district shapes with population. | Group sites by district on the map |
| Energy readings | `energy_readings` table | **Synthetic** monthly use per district. | Placeholder only; replace with real data |

## 2. External data sources

### Listings (sites for rent or sale)

| Source | Coverage | Access | Notes |
|---|---|---|---|
| [Lokalguiden](https://www.lokalguiden.se) | Premises to let, all of Sweden | Scraper in repo (sitemap + region search, respects robots.txt) | Coordinates and full text are in each page. Working. |
| [Verksamhetslokaler](https://www.verksamhetslokaler.se) | Premises to let | Scraper in repo (JSON-LD + Nominatim geocoding) | Needs `--contact`. Not working yet, per the commit message. |
| [Objektvision](https://objektvision.se) | Largest Swedish commercial marketplace (premises **and** properties for sale) | No public API found. Ask them about a data feed or partner access. | Best coverage of industrial sales and land |
| [Companyspace](https://companyspace.com/sv/sverige/available/industrilokaler/pageindex2) | ~3,400 industrial premises to let | Website | Check its terms before scraping |
| Municipal land offers (e.g. Stockholm stad, Södertälje, Norrtälje "lediga verksamhetsmark") | Industrial land owned by municipalities | Municipal websites | Often states the grid situation for the plot |

### Power and grid capacity (for the later "grid data" step)

| Source | What it gives | Access |
|---|---|---|
| [Vattenfall Eldistribution kapacitetskarta](https://www.vattenfalleldistribution.se/kapacitetskarta) | Indicative capacity for new connections in Vattenfall's area. First version June 2026. | Web map. Ask about a data export. |
| [Svenska kraftnät kapacitetskarta](https://flex-wiki.pages.dev/wiki/source-svk-kapacitetskarta-2026) | Transmission grid: indicative capacity for new withdrawal ("Uttag 2026") per area, plus reserved and applied-for capacity up to 2035. First version 27 May 2026. | svk.se web map. Figures are indicative and should be checked against SvK. |
| [Ellevio nätutvecklingsplan 2025–2034](https://ellevio.se/globalassets/content/natutvecklingsplaner/ellevios-natutvecklingsplan-2025-2034.pdf) | Ellevio's capacity situation and planned reinforcements. Covers about half of Stockholm's grid customers. | PDF. No public capacity map was found. |
| [Elförsörjning i Stockholms län](https://regionstockholm.se/49074a/contentassets/40d66a5523d24019aaa9032174c3bbac/elforsorjning-i-stockholms-lan) | Regional overview from Länsstyrelsen, Region Stockholm, SvK and Ellevio | PDF |
| [Länsstyrelsen capacity maps](https://www.lansstyrelsen.se/uppsala/miljo-och-vatten/energi--och-klimatomstallning/kapacitetskarta-for-uppsala-lan.html) | County-level capacity maps (Uppsala has one) | Web |
| [SCB kommunal och regional energistatistik (EN0203)](https://www.statistikdatabasen.scb.se/pxweb/sv/ssd/START__EN__EN0203__EN0203A) | Final energy use (MWh) per municipality, by consumer category and fuel, 2009–2023 | Open PxWeb API. Confirm that electricity is its own fuel row. |

Real **consumption** data per site isn't public; SCB gives it per municipality.
For per-site power, the listing text is the best source until grid operators
publish data per substation.

## 3. Schema

**Implemented** in `backend/app/models.py` (tables `sites`, `listings`,
`power_findings`, `site_power`), with the classifier in
`backend/app/power/classifier.py` and the API in `backend/app/routers/sites.py`.
In the code, `property_types` is a JSON list (so it works on SQLite too),
`sites.match_key` (city + street address) decides which listings are the same
site, and `grid_capacity` isn't built yet. Reference SQL:

```sql
-- One physical site. Several listings (sites, brokers) can describe the same site.
CREATE TABLE sites (
    site_id        bigserial PRIMARY KEY,
    address        text,
    city           text,
    lat            double precision,
    lon            double precision,
    geo_precision  text,                -- NULL = from the listing, 'address' or 'area' = geocoded
    property_types text[],              -- e.g. {Lagerlokal, Verkstad}
    is_industrial  boolean NOT NULL,    -- warehouse, workshop, logistics, industrial, land
    deal_type      text CHECK (deal_type IN ('rent', 'sale', 'both', 'unknown')),
    size_min_m2    numeric,
    size_max_m2    numeric,
    area_name      text,                -- district / area as written, e.g. 'Akalla, Stockholm'
    area_code      text REFERENCES areas(code)   -- district, when inside Stockholm (not built yet)
);

-- One advertisement on one website.
CREATE TABLE listings (
    listing_id     bigserial PRIMARY KEY,
    site_id        bigint NOT NULL REFERENCES sites,
    source         text NOT NULL,       -- lokalguiden | verksamhetslokaler | objektvision | ...
    source_id      text,
    url            text UNIQUE NOT NULL,
    full_text      text NOT NULL,       -- all free text scanned
    text_hash      text NOT NULL,       -- re-classify only when the text changes
    first_seen     timestamptz NOT NULL,
    last_seen      timestamptz NOT NULL,
    removed_at     timestamptz,
    -- Optional curated metadata (English), e.g. from a hand-made sheet.
    published_on   date,
    landlord       text,
    summary        text,                -- short power summary
    note           text                 -- reviewer's assessment
);

-- Evidence: one row per power statement found, with its sentence.
CREATE TABLE power_findings (
    finding_id     bigserial PRIMARY KEY,
    listing_id     bigint NOT NULL REFERENCES listings ON DELETE CASCADE,
    kind           text NOT NULL CHECK (kind IN (
                     'available', 'connection', 'fuse', 'expansion', 'unspecified', 'term',
                     'solar', 'charger', 'submeter')),
    value          numeric,
    unit           text CHECK (unit IN ('kW', 'MW', 'kVA', 'MVA', 'A')),
    value_kw       numeric,             -- MW/MVA × 1000; kVA taken as kW
    expansion_mode text CHECK (expansion_mode IN ('to', 'by')),
    sentence       text NOT NULL,
    extractor_version text NOT NULL
);

-- The classification of each site (from its listings' findings).
CREATE TABLE site_power (
    site_id                bigint PRIMARY KEY REFERENCES sites,
    category               text NOT NULL CHECK (category IN (
                             'available_now', 'below_threshold', 'needs_verification', 'excluded')),
    available_kw           numeric,     -- exact; used for sorting
    blocks_today           int,         -- floor(available_kw / 100); 0 when below threshold
    connection_kw          numeric,     -- total connection / transformer, if stated
    fuse_amps              int,
    expansion_mentioned    boolean NOT NULL DEFAULT false,
    expansion_mode         text CHECK (expansion_mode IN ('to', 'by')),
    expansion_amount_kw    numeric,     -- the figure as written
    expansion_potential_kw numeric,     -- 'to': the figure; 'by': available_kw + figure
    expansion_blocks       int,
    expansion_timing       text,
    expansion_conditions   text,
    evidence_sentence      text,
    classified_at          timestamptz NOT NULL,
    extractor_version      text NOT NULL,
    -- Filled in by a person after checking with the owner or grid operator.
    verified_kw            numeric,
    verified_at            timestamptz,
    verified_note          text
);

-- Later: grid capacity per area or substation.
CREATE TABLE grid_capacity (
    id            bigserial PRIMARY KEY,
    operator      text NOT NULL,        -- Vattenfall Eldistribution | Ellevio | Svenska kraftnät
    area_name     text,
    geometry      jsonb,                -- GeoJSON
    direction     text CHECK (direction IN ('uttag', 'inmatning')),
    available_mw  numeric,
    year          int,
    as_of         date NOT NULL,
    source_url    text
);

-- Views for the three outputs in the brief.
CREATE VIEW power_ranking AS
    SELECT s.*, p.* FROM site_power p JOIN sites s USING (site_id)
    WHERE p.category = 'available_now'
    ORDER BY p.available_kw DESC;              -- 790 kW above 710 kW

CREATE VIEW power_needs_verification AS
    SELECT s.*, p.* FROM site_power p JOIN sites s USING (site_id)
    WHERE p.category = 'needs_verification';
-- Expansion filter on any view: WHERE expansion_mentioned
```

The CSV files from `power_rank.py` (`sites.csv`, `ranking.csv`,
`needs_verification.csv`, `findings.csv`) have the same columns as `site_power`
plus the site fields. They can be loaded into these tables directly.

## 4. Classification rules (as implemented)

- **Available now**: a quantity in kW/MW/kVA/MVA in a clause that says it is free
  or usable today ("tillgänglig", "ledig", "kan tas ut", "available", "idag") and
  isn't about the connection or transformer. Blocks = floor(kW / 100). Several
  figures: the highest is used, and every figure is kept in `findings.csv`.
- **Vacant units (team decision, 2026-12-05)**: when a curator marks a listing
  `counts_as_available` (the unit is empty and the tenant gets its whole installed
  connection), the stated connection counts as kW free today. A fuse rating is
  converted as √3 × 400 V × I × 0.95 (docs/Connection size prioritisation rule) and
  rounded to whole kW. `site_power.available_basis` records how: `listing`,
  `installed_connection` or `fuse_at_400v`. Not marked, kept in "needs
  verification": not built yet, no connection installed, shared between units, no
  figure, doubtful figure, old listing (the reason is in the listing's note).
- **Below threshold**: as above, but under 100 kW. 0 blocks; expansion info kept.
- **Needs verification**: any figure for the connection, transformer, fuse
  (e.g. 3x250A) or capacity in general, any of the terms elkapacitet,
  anslutningseffekt, huvudsäkring, ställverk, transformator, nätstation,
  högspänning, mellanspänning, kraftanslutning, strömkapacitet, starkström,
  reservkraft, datahall, serverhall, datacenter, unspecified spare capacity
  ("god elkapacitet"), or expansion only. The evidence sentence is the one with the
  largest connection figure, else the largest fuse.
- **Amperage** counts only near power words, so house numbers ("Storgatan 17A")
  don't. "3x63A", "200 amp" and "250 ampere" always count. "500A" counts next to
  a strong word (säkring, elcentral, kraftanslutning, transformator, strömkapacitet,
  elkapacitet …). "500 A" with a space also counts next to el, ström, kraft,
  anslutning, kapacitet, kV or "in i fastigheten".
- **Excluded**: the only signals are solar (solceller, kWp), chargers
  (laddbox, laddplats) or submetering (undermätning, elmätare).
- **Expansion**: "kan utökas", "uppsäkring", "nätförstärkning", "bygga ut",
  "utbyggnad", "potential", "expandable", "upgrade" and similar; "ytterligare /
  additional" only next to a kW/MW figure. A cue right after a figure (">500 A, med
  möjlighet att utöka") counts even in a long bullet list. "till / to / upp till" = new total; "med / by /
  ytterligare / additional" = increase. Timing (years, quarters, "inom 6
  månader") and conditions ("efter …", "vid …", "after …") are captured.
- **Assumptions**: kVA is counted as kW (power factor ≈ 1). Fuse ratings aren't
  converted to kW (3×250 A ≈ 170 kW at 400 V), because the brief puts them in
  "needs verification".
