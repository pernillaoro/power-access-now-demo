#!/usr/bin/env python3
"""
Run all scrapers (Lokalguiden, Verksamhetslokaler) and save every prospect in
one file.

Each prospect is stored as ["link", [lat, lon], size_m2, ["keyword", ...]] in a JSON file.
Add --csv FILE for a detailed table with url, address and locale types.

Usage
  pip install requests
  python scrape_all.py --contact you@yourmail.com --region Göteborg Mölndal --out prospects.json

  --region NAME [NAME ...]       isolate one or more places; only their listings are downloaded
  --bbox S W N E                 optional extra filter on coordinates (does not reduce downloads)

  --sites lokalguiden            run one site only (--contact then optional)
  --limit 20                     fetch at most 20 new pages per site (testing)
  --only-with-keywords           skip listings with no electricity keyword
"""
from __future__ import annotations

import scrape_lokalguiden
import scrape_verksamhetslokaler
from common import apply_contact, make_arg_parser, warn_if_unbounded, write_output

SCRAPERS = {
    "lokalguiden": scrape_lokalguiden.scrape,
    "verksamhetslokaler": scrape_verksamhetslokaler.scrape,
}


def main() -> None:
    ap = make_arg_parser(__doc__, "prospects.json")
    ap.add_argument("--sites", nargs="+", choices=list(SCRAPERS), default=list(SCRAPERS))
    args = ap.parse_args()
    if "verksamhetslokaler" in args.sites and not args.contact:
        ap.error("--contact is required for verksamhetslokaler (Nominatim needs an identifying User-Agent)")
    apply_contact(args)
    warn_if_unbounded(args)

    records: list[dict] = []
    for site in args.sites:
        found = SCRAPERS[site](args.bbox, args.limit, args.region)
        print(f"{site}: {len(found)} listings in area")
        records += found
    write_output(records, args)


if __name__ == "__main__":
    main()
