from app.power.master_sheet import city_of, normalise, source_of


def test_city_of():
    assert city_of("Akalla, Sollentuna") == "Sollentuna"
    assert city_of("Frösön Östersund") == "Östersund"
    assert city_of(None) is None


def test_source_of():
    assert source_of("https://www.lokalguiden.se/lokal/x") == "lokalguiden"
    assert source_of("https://objektvision.se/Beskriv/1") == "objektvision"


def row(**kw):
    base = {"Rank": 9, "Link": "https://objektvision.se/Beskriv/9", "Address": "Testvägen 1", "Town / area": "Ås, Krokom",
            "Size m²": 1200, "Rent / Buy": "Buy (land)", "Power flags": "transformer,HV", "Stated connection": "800 A",
            "Connection kW (normalised)": 527, "Power text from listing": "El: 800 A", "Published": "2026-01-02"}
    return {**base, **kw}


def test_normalise_maps_the_columns():
    (r,), report = normalise([row()])
    assert (r["source"], r["city"], r["area_name"], r["deal_type"], r["locale_types"]) == (
        "objektvision", "Krokom", "Ås, Krokom", "sale", "Land")
    assert (r["power_flags"], r["sheet_kw"], r["sheet_stated"], r["text"]) == ("transformer,HV", 527, "800 A", "El: 800 A")
    assert report["written"] == 1


def test_normalise_skips_curated_links_and_joins_curated_addresses():
    rows, report = normalise([
        row(Link="https://www.lokalguiden.se/lokal/3-esbogatan-11-akalla"),  # in the curated Lokalguiden file
        row(Link="https://www.lokalguiden.se/lokal/2-esbogatan-11-akalla", Address="Esbogatan 11",
            **{"Town / area": "Akalla, Sollentuna"}),
    ])
    assert report["skipped_curated"] == 1 and report["joined_curated"] == 1
    assert rows[0]["city"] == "Sollentuna"


def test_town_inside_the_address_field():
    from app.power.master_sheet import split_address
    assert split_address("Gränsbovägen 8 (4428 kvm), Stockholm, Södertälje", None) == ("Gränsbovägen 8", "Stockholm, Södertälje")
    assert split_address("Lediga lagerlokaler", None) == ("Lediga lagerlokaler", None)
    assert split_address("Torshamnsgatan 48 - Corem Property Group", None) == ("Torshamnsgatan 48", None)


def test_overrides_correct_and_exclude_rows():
    fixes = {
        "https://objektvision.se/Beskriv/9": {"url": "x", "address": "", "town": "Storfors", "exclude": ""},
        "https://objektvision.se/Beskriv/10": {"url": "y", "address": "", "town": "", "exclude": "yes"},
    }
    rows, report = normalise([row(Address="Storfors", **{"Town / area": None}),
                              row(Link="https://objektvision.se/Beskriv/10")], fixes)
    assert report["excluded"] == 1 and report["corrected"] == 1
    assert (rows[0]["address"], rows[0]["area_name"], rows[0]["city"]) == (None, "Storfors", "Storfors")


def test_same_address_different_town_spelling_is_one_site():
    from app.power.master_sheet import same_town, town_from_url
    assert same_town("Byske", "Byske Skellefteå")
    assert same_town("Mölnlycke/Landvetter Härryda", "Mölnlycke-Landvetter, Landvetter")
    assert not same_town("Södermalm, Stockholm", "Kungsholmen, Stockholm")
    assert town_from_url("https://www.corem.se/lediga-lokaler/stockholm/kista/kistagangen-12-2/") == "Kista, Stockholm"
    rows, _ = normalise([
        row(Link="https://objektvision.se/Beskriv/1", Address="Storgatan 4", **{"Town / area": "Byske"}),
        row(Link="https://objektvision.se/Beskriv/2", Address="Storgatan 4", **{"Town / area": "Byske Skellefteå"}),
        row(Link="https://objektvision.se/Beskriv/3", Address="Storgatan 4", **{"Town / area": "Södermalm, Stockholm"}),
    ])
    assert rows[0]["city"] == rows[1]["city"] != rows[2]["city"]
    assert town_from_url("https://www.lokalguiden.se/lokal/55-kistag%C3%A5ngen-12-kista", "Kistagången 12") == "Kista"
    assert town_from_url("https://www.lokalguiden.se/lokal/ralav%C3%A4gen-1", "Ralavägen 1") is None
