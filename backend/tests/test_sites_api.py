import pytest

from app import config


def names(page):
    return [s["city"] for s in page["items"]]


def test_ranking_sorted_by_exact_kw(client):
    page = client.get("/api/sites/ranking").json()
    kws = [s["power"]["available_kw"] for s in page["items"]]
    assert kws == sorted(kws, reverse=True)
    assert all(s["power"]["blocks_today"] >= 1 for s in page["items"])
    # 790 kW ranks above 710 kW, though both are 7 blocks.
    assert names(page).index("Jordbro") < names(page).index("Kungens kurva")
    assert [s["rank"] for s in page["items"]] == list(range(1, page["total"] + 1))


def test_brief_example_site(client):
    site = next(s for s in client.get("/api/sites/ranking").json()["items"] if s["city"] == "Västberga")
    p = site["power"]
    assert (p["available_kw"], p["blocks_today"], p["connection_kw"]) == (450, 4, 3000)
    assert (p["expansion_mode"], p["expansion_potential_kw"], p["expansion_blocks"]) == ("to", 1000, 10)
    assert site["listing_count"] == 2  # two listings of the same address merged
    assert site["is_sample"] is True


def test_needs_verification_view(client):
    page = client.get("/api/sites/needs-verification").json()
    assert page["total"] == 5
    assert all(s["power"]["category"] == "needs_verification" for s in page["items"])
    assert all(s["power"]["blocks_today"] is None for s in page["items"])


def test_expansion_filter_across_categories(client):
    page = client.get("/api/sites", params={"expansion": True}).json()
    cats = {s["power"]["category"] for s in page["items"]}
    assert {"available_now", "below_threshold", "needs_verification"} <= cats
    assert all(s["power"]["expansion_mentioned"] for s in page["items"])
    ranked = client.get("/api/sites/ranking", params={"expansion": False}).json()
    assert not any(s["power"]["expansion_mentioned"] for s in ranked["items"])


def test_filters_and_paging(client):
    assert client.get("/api/sites", params={"category": "excluded"}).json()["total"] == 2
    industrial = client.get("/api/sites", params={"industrial_only": True}).json()
    assert "Kista" not in names(industrial)  # the office
    assert client.get("/api/sites", params={"min_kw": 1000}).json()["total"] == 2
    first = client.get("/api/sites/ranking", params={"limit": 2}).json()
    second = client.get("/api/sites/ranking", params={"limit": 2, "offset": 2}).json()
    assert first["total"] == second["total"] == 5
    assert second["items"][0]["rank"] == 3
    assert client.get("/api/sites", params={"include_sample": False}).json()["total"] == 0


def test_detail_has_evidence(client):
    site_id = client.get("/api/sites/ranking").json()["items"][0]["id"]
    d = client.get(f"/api/sites/{site_id}").json()
    assert d["findings"] and all(f["sentence"] for f in d["findings"])
    assert d["listings"][0]["url"].startswith("https://example.invalid/")
    assert client.get("/api/sites/999999").status_code == 404


def test_geojson_and_stats(client):
    fc = client.get("/api/sites/geojson", params={"category": "available_now"}).json()
    assert len(fc["features"]) == 5
    assert fc["features"][0]["geometry"]["type"] == "Point"
    s = client.get("/api/sites/stats").json()
    assert s["by_category"] == {"available_now": 5, "below_threshold": 1, "needs_verification": 5, "excluded": 2}
    assert s["listings"] == 14 and s["sites"] == 13


# ---- writes --------------------------------------------------------------------------
@pytest.fixture()
def admin(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_TOKEN", "secret")
    return {"Authorization": "Bearer secret"}


LISTING = {
    "url": "https://example.invalid/new/1",
    "text": "Lager. 900 kW tillgängligt idag.",
    "address": "Testgatan 5",
    "city": "Solna",
    "property_types": ["Lagerlokal"],
}


def test_writes_disabled_without_token(client):
    assert client.post("/api/listings", json=[LISTING]).status_code == 403


def test_writes_need_the_right_token(client, admin):
    assert client.post("/api/listings", json=[LISTING], headers={"Authorization": "Bearer nope"}).status_code == 401


def test_post_listing_then_update_text(client, admin):
    r = client.post("/api/listings", json=[LISTING], headers=admin).json()
    assert r["new"] == 1
    site_id = r["site_ids"][0]
    assert client.get(f"/api/sites/{site_id}").json()["power"]["available_kw"] == 900
    # Same text again: nothing to do.
    assert client.post("/api/listings", json=[LISTING], headers=admin).json()["unchanged"] == 1
    # New text: reclassified.
    changed = {**LISTING, "text": "Lager. 50 kW ledigt idag."}
    assert client.post("/api/listings", json=[changed], headers=admin).json()["updated"] == 1
    assert client.get(f"/api/sites/{site_id}").json()["power"]["category"] == "below_threshold"


def test_verification_is_kept_on_reclassification(client, admin):
    site_id = client.get("/api/sites/needs-verification").json()["items"][0]["id"]
    r = client.patch(f"/api/sites/{site_id}/verification", json={"verified_kw": 400, "note": "Nätägaren 2026-12-05"}, headers=admin)
    assert r.status_code == 200
    p = r.json()["power"]
    assert p["verified_kw"] == 400 and p["verified_at"] and p["category"] == "needs_verification"

    # The listing text changes and the site is reclassified: the verification stays.
    site = client.get(f"/api/sites/{site_id}").json()
    changed = {
        "url": site["listings"][0]["url"], "text": "Nu finns 300 kW tillgängligt idag.",
        "address": site["address"], "city": site["city"], "property_types": site["property_types"],
    }
    assert client.post("/api/listings", json=[changed], headers=admin).json()["updated"] == 1
    p = client.get(f"/api/sites/{site_id}").json()["power"]
    assert p["category"] == "available_now" and p["available_kw"] == 300
    assert p["verified_kw"] == 400 and p["verified_note"] == "Nätägaren 2026-12-05"


def test_curated_fields_are_served(client, admin):
    body = {**LISTING, "url": "https://example.invalid/new/curated", "address": "Kurerad väg 1",
            "area_name": "Veddesta, Järfälla", "landlord": "Example AB", "published_on": "2026-09-01",
            "summary": "Distribution board approx. 300 A", "note": "Good",
            "lat": 59.408, "lon": 17.822}
    site_id = client.post("/api/listings", json=[body], headers=admin).json()["site_ids"][0]
    d = client.get(f"/api/sites/{site_id}").json()
    assert (d["area_name"], d["landlord"], d["published_on"], d["note"]) == ("Veddesta, Järfälla", "Example AB", "2026-09-01", "Good")
    assert d["listings"][0]["summary"] == "Distribution board approx. 300 A"
    feature = next(f for f in client.get("/api/sites/geojson").json()["features"] if f["properties"]["id"] == site_id)
    assert feature["geometry"]["coordinates"] == [17.822, 59.408]
    assert feature["properties"]["landlord"] == "Example AB"


def test_missing_columns_are_added_to_an_old_database(tmp_path):
    from sqlalchemy import inspect, text

    from app.db import Base, add_missing_columns, make_engine

    eng = make_engine(f"sqlite:///{tmp_path / 'old.db'}")
    Base.metadata.create_all(eng)
    with eng.begin() as conn:  # simulate a database made before the curated columns existed
        conn.execute(text('ALTER TABLE listings DROP COLUMN landlord'))
        conn.execute(text('ALTER TABLE sites DROP COLUMN area_name'))
    assert set(add_missing_columns(eng)) == {"listings.landlord", "sites.area_name"}
    assert "landlord" in {c["name"] for c in inspect(eng).get_columns("listings")}
    assert add_missing_columns(eng) == []


def test_vacant_unit_counts_its_installed_connection(client, admin):
    """A curator marks a vacant unit: the fuse, converted at 400 V / cos φ 0.95, is available today."""
    base = {**LISTING, "url": "https://example.invalid/new/fuse", "address": "Säkringsgatan 8",
            "text": "Lager. Huvudsäkring 800 A."}
    site_id = client.post("/api/listings", json=[base], headers=admin).json()["site_ids"][0]
    assert client.get(f"/api/sites/{site_id}").json()["power"]["category"] == "needs_verification"

    # Same text, now marked: reclassified without a text change.
    r = client.post("/api/listings", json=[{**base, "counts_as_available": True}], headers=admin).json()
    assert r["unchanged"] == 1
    p = client.get(f"/api/sites/{site_id}").json()["power"]
    assert (p["category"], p["available_kw"], p["blocks_today"], p["available_basis"]) == (
        "available_now", 527, 5, "fuse_at_400v")
    assert site_id in [s["id"] for s in client.get("/api/sites/ranking").json()["items"]]

    # Unmarked again: back to needs verification.
    client.post("/api/listings", json=[{**base, "counts_as_available": False}], headers=admin)
    p = client.get(f"/api/sites/{site_id}").json()["power"]
    assert (p["category"], p["available_kw"], p["available_basis"]) == ("needs_verification", None, None)


def test_marked_site_without_a_size_stays_in_verification(client, admin):
    body = {**LISTING, "url": "https://example.invalid/new/nofig", "address": "Okänd väg 1",
            "text": "Lager med egen transformator.", "counts_as_available": True}
    site_id = client.post("/api/listings", json=[body], headers=admin).json()["site_ids"][0]
    assert client.get(f"/api/sites/{site_id}").json()["power"]["category"] == "needs_verification"


def test_stated_kw_has_listing_basis(client):
    p = client.get("/api/sites/ranking").json()["items"][0]["power"]
    assert p["available_basis"] == "listing"


def test_upload_without_the_mark_keeps_it(client, admin):
    base = {**LISTING, "url": "https://example.invalid/new/keep", "address": "Behållgatan 2",
            "text": "Lager. Huvudsäkring 400 A."}
    site_id = client.post("/api/listings", json=[{**base, "counts_as_available": True}], headers=admin).json()["site_ids"][0]
    client.post("/api/listings", json=[base], headers=admin)  # e.g. a scraper re-posting the listing
    assert client.get(f"/api/sites/{site_id}").json()["power"]["available_basis"] == "fuse_at_400v"


# ---- master sheet: sheet figures, flags and the data work list -------------------------------------------
def test_sheet_figure_fills_a_gap_in_the_text(client, admin):
    """The excerpt states '1 600 A' in a form the rules don't read: the sheet's figure is used, flagged."""
    body = {**LISTING, "url": "https://example.invalid/m/1", "address": "Arkgatan 1",
            "text": "Miljöcertifiering: BREEAM Excellent- Elanslutning: 1 600 A- Uppvärmning: Fjärrvärme",
            "sheet_kw": 1053, "sheet_stated": "1600 A"}
    site_id = client.post("/api/listings", json=[body], headers=admin).json()["site_ids"][0]
    s = client.get(f"/api/sites/{site_id}").json()
    assert (s["power"]["category"], s["power"]["fuse_amps"]) == ("needs_verification", 1600)
    assert "verify" in s["todo"] and "extrapolate" not in s["todo"]
    assert "team's sheet (1600 A)" in s["todo_note"]


def test_text_wins_and_disagreement_is_flagged(client, admin):
    body = {**LISTING, "url": "https://example.invalid/m/2", "address": "Arkgatan 2",
            "text": "Lager. Huvudsäkring 800 A.", "sheet_kw": 1000, "sheet_stated": "1 MW"}
    site_id = client.post("/api/listings", json=[body], headers=admin).json()["site_ids"][0]
    s = client.get(f"/api/sites/{site_id}").json()
    assert s["power"]["fuse_amps"] == 800 and s["power"]["connection_kw"] is None
    assert "Sheet reads 1,000 kW; the listing text reads 527 kW" in s["todo_note"]


def test_flags_without_a_figure_need_verifying_and_an_estimate(client, admin):
    body = {**LISTING, "url": "https://example.invalid/m/3", "address": "Arkgatan 3", "text": "",
            "power_flags": ["transformer", "HV"]}
    site_id = client.post("/api/listings", json=[body], headers=admin).json()["site_ids"][0]
    s = client.get(f"/api/sites/{site_id}").json()
    assert s["power"]["category"] == "needs_verification"
    assert s["power_flags"] == ["HV", "transformer"]
    assert {"verify", "extrapolate"} <= set(s["todo"])
    assert s["todo_note"] == "Listing mentions HV, transformer without a figure"


def test_listing_without_power_is_stored_for_later(client, admin):
    body = {"url": "https://example.invalid/m/4", "text": "", "address": "Storgatan", "size_min_m2": 2000,
            "size_max_m2": 2000}
    client.post("/api/listings", json=[body], headers=admin)
    stats = client.get("/api/sites/stats").json()
    assert stats["stored_sites"] > stats["sites"]  # stored, but not in the power lists
    page = client.get("/api/worklist", params={"task": "complete", "missing": "coordinates"}).json()
    s = next(i for i in page["items"] if i["url"] == "https://example.invalid/m/4")
    assert s["power"] is None
    assert s["todo"] == ["complete", "extrapolate"]
    assert {"coordinates", "address", "town", "power_figure"} <= set(s["missing"])
    assert stats["todo"]["extrapolate"] >= 1


def test_worklist_csv(client):
    r = client.get("/api/worklist", params={"task": "verify", "format": "csv"})
    assert r.headers["content-type"].startswith("text/csv")
    head, *rows = r.text.splitlines()
    assert head.startswith("id,todo,missing,todo_note") and rows


def test_reposting_without_sheet_fields_keeps_them(client, admin):
    body = {**LISTING, "url": "https://example.invalid/m/5", "address": "Arkgatan 5", "text": "",
            "power_flags": ["datacenter"]}
    site_id = client.post("/api/listings", json=[body], headers=admin).json()["site_ids"][0]
    client.post("/api/listings", json=[{**body, "power_flags": []}], headers=admin)
    assert client.get(f"/api/sites/{site_id}").json()["power_flags"] == ["datacenter"]


def test_sheet_excerpt_never_replaces_full_text(client, admin):
    full = {**LISTING, "url": "https://example.invalid/m/6", "address": "Arkgatan 6",
            "text": "Lager. Huvudsäkring 800 A. Lång annonstext."}
    site_id = client.post("/api/listings", json=[full], headers=admin).json()["site_ids"][0]
    excerpt = {"url": full["url"], "text": "säkring 800", "text_is_excerpt": True, "power_flags": ["HV"]}
    client.post("/api/listings", json=[excerpt], headers=admin)
    s = client.get(f"/api/sites/{site_id}").json()
    assert s["power"]["fuse_amps"] == 800 and s["power_flags"] == ["HV"]


def test_check_note_anywhere_flags_verify(client, admin):
    body = {**LISTING, "url": "https://example.invalid/m/7", "address": "Arkgatan 7",
            "note": "Very strong · Check: not built yet"}
    site_id = client.post("/api/listings", json=[body], headers=admin).json()["site_ids"][0]
    s = client.get(f"/api/sites/{site_id}").json()
    assert "verify" in s["todo"] and s["todo_note"] == "Check: not built yet"


def test_removed_listing_takes_its_empty_site_with_it(client, admin):
    from app.main import app
    from app.db import get_session
    from app.power.ingest import remove_listings
    body = {**LISTING, "url": "https://example.invalid/m/fi", "address": "Sahavägen 1"}
    site_id = client.post("/api/listings", json=[body], headers=admin).json()["site_ids"][0]
    session = next(app.dependency_overrides[get_session]())
    assert remove_listings(session, {body["url"]}) == 1
    assert client.get(f"/api/sites/{site_id}").status_code == 404


def test_other_points_are_sites_without_power(client, admin):
    body = {"url": "https://example.invalid/m/pt", "text": "", "address": "Lagergatan 3", "city": "Ort",
            "lat": 59.1, "lon": 18.1, "size_min_m2": 1200, "size_max_m2": 1200}
    site_id = client.post("/api/listings", json=[body], headers=admin).json()["site_ids"][0]
    page = client.get("/api/sites/other-points").json()
    assert [site_id, 18.1, 59.1, 1200, "Lagergatan 3 · Ort"] in page["items"]
    power_ids = {s["id"] for s in client.get("/api/sites", params={"limit": 500}).json()["items"]}
    assert not power_ids & {i[0] for i in page["items"]}
