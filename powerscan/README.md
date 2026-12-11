# Property Power Scan

Collects Swedish commercial premises (rent and buy) that are likely to have a large
electrical connection, ranks them by connection size in kW, and writes a Master list
and a Coverage report. The brief is `../../property-power-scan-spec.md`; the
requirements, design and task list are in `../../.kiro/specs/property-power-scan/`.

## Setup

```bash
cd EnergyAds/powerscan
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"      # Windows; use .venv/bin/pip on macOS/Linux
```

Set a real, monitored contact address in `config/output.yaml` before any live run. It
is sent in the User-Agent.

## Demo (no network)

The demo reads the sample Objektvision browser export in `tests/fixtures/`. It contains
the ten known top sites from the 2026-12-05 manual run plus a few listings that should
be filtered out (a small office, a 63 A workshop and a lager whose only kW figure is an
EV charger).

```bash
# Print the run summary only; nothing is written.
python -m src.run --sources objektvision --objektvision-export tests/fixtures/objektvision_export.csv --dry-run

# Write the files to a demo folder instead of output/ and state/.
python -m src.run --sources objektvision --objektvision-export tests/fixtures/objektvision_export.csv \
    --out demo/output --state demo/seen.json --no-spot-check
```

The second command writes `master_<date>.xlsx` (sheets `Master` and `Coverage`),
`master_latest.csv`, `new_<date>.csv` and `summary_<date>.md`. It also writes
`DISCOVERY.md`, which lists the files Discovery found and the schema it adopted.

Isolated pieces to show:

```bash
python -m pytest tests/test_normalise.py -q          # brief §11 examples: 800 A → 527 kW → P1, chargers ignored, …
python -m pytest tests/test_dedupe_rank.py -q        # merging the same premises across sources, ranking
python -m pytest tests/test_state.py -q              # first-seen dates, removal after 3 missed runs
python -m pytest tests/test_adapters.py -q           # each adapter against saved pages, no network
python -m pytest tests/test_run.py -q                # whole pipeline on fixtures, CLI flags
python -m pytest -q                                  # everything (234 tests)
```

## Full run

```bash
python -m src.run                                    # every source
python -m src.run --sources lokalguiden,newsec       # some sources; others are "not selected"
python -m src.run --since 2026-11-01 --max-per-source 50
```

Options: `--sources a,b`, `--since YYYY-MM-DD`, `--dry-run`, `--max-per-source N`,
`--out DIR`, `--state FILE`, `--objektvision-export FILE`, `--no-spot-check`.
A malformed option exits with status 2. A failed acceptance check exits with status 1
and names the check in the summary.

A full run is slow on purpose: requests to each host are spaced (`config/output.yaml`,
`fetch.min_interval_s`, default 0.5 s), and Lokalguiden alone has about 10,000 listings.
Bolagsplatsen has about 2,900 ads.

### Objektvision

Objektvision shows a Cloudflare bot check, and the pipeline never bypasses it. A
person collects the listings in a signed-in browser and saves them as
`input/objektvision_export.csv` with the columns
`url, kind, title, address, town, text, published, area_m2`. Without that file
Objektvision is reported as `No` in Coverage.

### Schedule

Run daily between 06:00 and 07:00 Europe/Stockholm, outside portal peak hours.

cron (server clock set to Europe/Stockholm):

```cron
CRON_TZ=Europe/Stockholm
15 6 * * * cd /srv/EnergyAds/powerscan && .venv/bin/python -m src.run >> output/cron.log 2>&1
```

Windows Task Scheduler (machine in Swedish time):

```powershell
schtasks /Create /TN "PowerScan" /SC DAILY /ST 06:15 `
  /TR "cmd /c cd /d C:\path\EnergyAds\powerscan && .venv\Scripts\python.exe -m src.run"
```

## Layout

| Path | Role |
|---|---|
| `config/sources.yaml` | every source in brief §9: method, entry points, skip reasons |
| `config/rules.yaml` | thresholds, regexes and labels (single source of truth) |
| `config/output.yaml` | contact address, fetch limits, optional `sheet_url` |
| `src/clean.py`, `src/extract.py` | description cleaning; area, amperes, kW/MW, flags |
| `src/normalise.py` | kW_norm, Basis, Priority |
| `src/filter.py`, `src/dedupe.py`, `src/rank.py` | scope rule, merging, ranking |
| `src/state.py` | `state/seen.json`: first seen, missed runs, removals |
| `src/adapters/` | one adapter per source type |
| `src/fetch.py`, `src/compliance.py` | robots.txt, rate limits, backoff, bot-check stop, scrubbing |
| `src/discovery.py`, `src/write_output.py`, `src/validate.py`, `src/report.py` | discovery, files, checks, summary |
| `src/run.py` | the CLI |

## Compliance

- Skip sources (Blocket, Hemnet, Fastighetsbyrån, …) are never contacted. Fastighetsbyrån
  stays off unless `docs/permissions/fastighetsbyran.md` exists.
- robots.txt is read for every host and recorded in Coverage.
- A host is stopped after 3 consecutive 403/429 answers or on any CAPTCHA/bot-check page.
- E-mail addresses and phone numbers are removed from every output text field. The
  evidence text is capped at 250 characters. Contact persons from APIs are never read.
- The pipeline does not send messages or submit forms.

## Optional spreadsheet target

Set `output.sheet_url` in `config/output.yaml`, install `pip install -e ".[sheets]"`,
and point `GOOGLE_APPLICATION_CREDENTIALS` at a service-account file. The pipeline
replaces only the `Master` and `Coverage` tabs. If the upload fails, the local files
are kept and the summary reports the failure.
