# Data sources (to do)

Everything in `data/` and the seeded readings are placeholders. Places to look
for real data:

| Need | Candidate source | Notes |
|---|---|---|
| District boundaries | Stockholms stad open data portal; Lantmäteriet | Replace `data/stockholm_districts.geojson`; keep `code`, `name`, `population` properties. Must be WGS84 (EPSG:4326). |
| Finer areas | SCB DeSO / RegSO statistical areas | Smaller units, good for heat maps; same file format. |
| Population | SCB; Stockholms stad statistics | Per area, per year. |
| Electricity / heating use | Energimyndigheten, SCB municipal energy statistics, Ellevio / Stockholm Exergi (by agreement) | Often only available per municipality; finer data usually needs a partner. |
| Local production | Energimyndigheten solar statistics, grid operator connection data | |

## Site listings: data work list

The master sheet (`data/master_listings.csv`) stores every listing, also those
without a power figure. `GET /api/worklist?task=…` lists what still needs doing
(see `backend/app/power/todo.py`); `&format=csv` gives a spreadsheet to fill in:

| Task | Meaning | How to close it |
|---|---|---|
| verify | Free capacity today is unknown, the figure is only from the sheet, or the sheet and listing disagree | Ask the owner or grid operator; record with `PATCH /api/sites/{id}/verification` |
| complete | No coordinates, street address, town or size | Re-read the listing page (scraper agents) and re-post it to `POST /api/listings` |
| extrapolate | No power figure at all | Estimate from size, property type and region with a model fitted on sites that have figures |

## Adding a new importer

1. Write `backend/app/importers/<source>.py` that reads the raw file or API.
2. Map each row to an area `code` and a month.
3. Write `EnergyReading` rows with `source="<source>"`, or POST to `/api/readings`.

Use a separate `source` value for each dataset. Sample rows use
`source="synthetic-sample"`, so you can delete them once real data is loaded.
