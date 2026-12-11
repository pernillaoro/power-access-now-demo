# Adding news sources

This file describes how to add news and other public signals to the existing pipeline, which already collects listings from Objektvision and Lokalguiden. The goal is the same: find places in Sweden where a small data centre (about 1 MW) could get power quickly.

## 1. What we are looking for

Listings show premises that are **available now**. News shows places where **grid capacity is about to free up**, often before the premises reach a listing site.

A news item is a signal when a large electricity user at a physical site in Sweden:

| Signal | Swedish words to look for | Example |
|---|---|---|
| Closes a factory or site | nedläggning, läggs ner, stänger fabriken, avvecklar produktionen | Valmet closes production in Sundsvall |
| Goes bankrupt | konkurs, konkursförvaltare, rekonstruktion | Cinis Fertilizer, Köpmanholmen |
| Cuts back sharply | varsel, neddragning, flyttar produktionen, minskar kapaciteten | Departments moving out of Sollefteå hospital |
| Sells an industrial property | industrifastighet säljs, säljer fabriken, avyttrar | |
| Cancels a large planned project | projektet läggs ner, investeringen stoppas, drar sig ur | A cancelled electrolyser or battery plant |

**Exclude:**
- Planned or existing data centres. They are competitors for the same capacity, the opposite of what we want.
- Companies that are expanding (new factory, more staff, larger connection).
- Offices, shops and homes.
- Anything without a physical site in Sweden.
- Sites where a new owner restarts production, or the power is booked again. Keep them only with `availability: "omstart"`, which scores low.

## 2. Sources

Ordered by expected value per effort.

| # | Source | What it gives | How to read it | Notes |
|---|---|---|---|---|
| 1 | Google News RSS | Closures, layoffs, bankruptcies from all Swedish outlets | `https://news.google.com/rss/search?q=<query>&hl=sv&gl=SE&ceid=SE:sv` | Easiest start. One feed per search phrase (see section 3). Links go via Google; follow them to the article. |
| 2 | Post- och Inrikes Tidningar (poit.bolagsverket.se) | Official bankruptcy and liquidation notices | Search notices by type (konkurs) and date | Strongest early signal. Filter to manufacturing companies (SNI codes 10–33) with a production address. Check the terms before scraping. |
| 3 | Eurofound Restructuring Monitor | Larger closures and layoffs in Sweden, with location and job numbers | `https://apps.eurofound.europa.eu/restructuring-events/countries/Sweden` | Few items, but well structured. |
| 4 | Press release services: MFN, Cision, Mynewsdesk | Company announcements (closures, property sales) | RSS or company news pages | Good for listed property and industrial companies. |
| 5 | Kronofogden auctions (auktionstorget.kronofogden.se) | Industrial properties sold under enforcement | Listings and valuation PDFs | Valuation PDFs often describe the building and its installations. |
| 6 | Arbetsförmedlingen layoff statistics (varsel) | Layoffs per county and month | Monthly statistics | Weak alone. Use it to pick which regions to search harder. |
| 7 | Property news: Fastighetsvärlden, Fastighetssverige, Realtid, Dagens PS, SVT lokalt | Industrial property deals, closures | Web pages and RSS where offered | Fastighetsnytt is paywalled and could not be read automatically in our tests. Include it only if the team has a login and the terms allow it. |

Before scraping any site, check its terms of use and `robots.txt`. If scraping isn't allowed, use the RSS feed, an API, or a manual snapshot for the demo.

## 3. Search phrases

Use these as Google News queries. Combine with a place name to narrow down, e.g. `nedläggning fabrik Sundsvall`.

```
"läggs ner" fabrik
nedläggning fabrik
"stänger fabriken"
"avvecklar produktionen"
konkurs industri
konkurs tillverkning
varsel produktion
"flyttar produktionen"
industrifastighet säljs
"säljer fabriken"
"investeringen stoppas"
```

Run each phrase daily and keep only items from the last 30 days.

## 4. Pipeline steps

1. **Fetch:** read each RSS feed or source page. Store the raw item (title, url, date, source).
2. **Deduplicate the articles:** the same event is reported by many outlets. Group items about the same company and place within 14 days and keep one, with links to all sources.
3. **Filter cheaply:** drop items with none of the signal words in section 1, or with exclusion words (`datacenter`, `expanderar`, `nyanställer`, `bygger ut`).
4. **Extract with an LLM:** send the article text to the model with the prompt in section 6. It returns one JSON object in the schema in section 5, or `null` if the article isn't a valid signal.
5. **Geocode:** turn `place` into lat/lon. The town or industrial area is precise enough. Lantmäteriet's address services or OpenStreetMap Nominatim both work; respect Nominatim's usage policy (max one request a second, own user agent).
6. **Deduplicate against existing places:** skip a signal if a listing or earlier signal has the same address, or the same company at the same place.
7. **Score and store:** use the same scoring as the listings (section 7) and save to the same table, with `source_name` set to the outlet.

## 5. Output schema

Same fields as the listings, so news and listings show up together on the map.

| Field | Type | Meaning |
|---|---|---|
| `name` | string | Short name, e.g. "Valmets tillverkning" |
| `place` | string | Area and municipality, e.g. "Sundsvall" |
| `lat`, `lon` | number | WGS84, approximate is fine |
| `kind` | string | One of `Konkurs`, `Nedläggning`, `Neddragning`, `Till salu`, `Ledig lokal`, `Nyproduktion`, `Mark` |
| `what` | string | One sentence on what happened |
| `power_text` | string | What the source says about electricity, quoted. Otherwise "Ingen eluppgift i källan" |
| `power_short` | string | 2–3 words, e.g. "Tung industri", "El okänd" |
| `amps`, `mw` | number or null | Only figures stated in the source |
| `power_words` | boolean | True if the source mentions transformator, högspänning, mellanspänning, ställverk, reservkraft, abonnerad effekt or similar |
| `heavy` | boolean | True for heavy industry or very large users where no figure is given (factories, mills, process industry, large hospitals) |
| `area_text`, `area_m2` | string, number or null | Area as written, and the largest figure as a number |
| `availability` | string | One of `konkurs`, `nedlaggning`, `neddragning`, `till_salu`, `ledig`, `nyproduktion`, `omstart` |
| `status` | string | Short, e.g. "Avveckling sep 2026 – mar 2027" |
| `actor` | string | The company or owner |
| `date` | string | Date of the event or article, YYYY-MM-DD |
| `source_name`, `source_url` | string | Outlet name and article URL (https only) |
| `first_seen` | string | When the pipeline first found it, YYYY-MM-DDTHH:MM |

**Rule:** every value comes from the article itself. Never fill in figures from memory or guesses. If the article doesn't say, leave the field null or "".

## 6. Extraction prompt

```
You read Swedish news articles for a project that looks for physical sites in
Sweden where a large electricity user is closing, going bankrupt or cutting back, so
that grid capacity may free up for a ~1 MW data centre.

Return null if the article is not about such a site, or if it is about a data centre,
an expanding company, offices, shops, homes, or a site outside Sweden.

Otherwise return one JSON object with exactly these fields:
name, place, kind, what, power_text, power_short, amps, mw, power_words, heavy,
area_text, area_m2, availability, status, actor, date, source_name, source_url.

Rules:
- Use only facts stated in the article. Unknown values are null or "".
- power_text quotes the article's own words about electricity, or is
  "Ingen eluppgift i källan".
- heavy is true only for heavy industry or very large users without a stated figure.
- availability is "omstart" if a new owner restarts the site or the capacity is
  being booked again.
- Write text values in Swedish.

Article:
<title>
<date>
<url>
<text>
```

## 7. Scoring (same as the map)

Total 0–100. Location is not part of the score.

- **Power (0–50):** 1 MW or more (about 1,500 A at 400 V) gives 40; about 500 A or more 25; about 250 A or more 15. Heavy industry with no figure 20. Power words (`power_words`) add 10.
- **Size (0–25):** largest area 10,000 m² or more 25; 4,000 m² 18; 1,500 m² 12; 500 m² 6; smaller 2. Heavy industry with no stated area 15.
- **Availability (0–25):** konkurs or nedläggning 25; ledig or till salu 20; neddragning 12; nyproduktion 8; omstart 3.

High = 60 or more, Medium = 35–59, Low = under 35.

Amperes to kW: `kW ≈ A × 0.4 kV × √3 × 0.95 ≈ A × 0.66`.

## 8. Known limitations

- News rarely states power figures. Most news signals score on `heavy` and `availability`, so a human should check them before contacting anyone.
- A closure doesn't mean the connection is free: the grid company may reallocate it, or the owner may keep the subscription. Treat news signals as leads, not answers.
- Place names in articles are often just a town. The map position is then approximate.
- The local grid company differs by area (for example Övik Energi in parts of Örnsköldsvik, not Vattenfall), which matters when matching signals to capacity data.
