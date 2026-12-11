"""Acceptance checks from docs/site-carbon-intensity-spec.md §10, with a fake API."""
from datetime import datetime

import pytest
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.carbon import run as carbon_run
from app.carbon import settings
from app.carbon.texts import ZoneFigures, band, classify, texts
from app.carbon.zones import zone_for
from app.db import Base, make_engine
from sqlalchemy import select

from app.models import CarbonHistory, Listing, Site, ZoneCarbon


# ---- classification -------------------------------------------------------------------------------
@pytest.mark.parametrize("value,cls", [(0, "A"), (49, "A"), (50, "B"), (149, "B"), (150, "C"), (299, "C"),
                                       (300, "D"), (499, "D"), (500, "E"), (900, "E")])
def test_classes(value, cls):
    assert band(value)[1] == cls


def test_class_prefers_long_term_then_24h_then_latest():
    assert classify(ZoneFigures("SE-SE3", latest=600, avg_24h=120, avg_long_term=30)) == "A"
    assert classify(ZoneFigures("SE-SE3", latest=600, avg_24h=120)) == "B"
    assert classify(ZoneFigures("SE-SE3", latest=600)) == "E"
    assert classify(ZoneFigures("SE-SE3")) is None


# ---- texts ----------------------------------------------------------------------------------------
def test_t2_swedish_text_exactly_as_in_the_spec():
    f = ZoneFigures("SE-SE3", avg_24h=27, min_24h=19, max_24h=38)
    tid, sv, en = texts(f)
    assert tid == "T2"
    assert sv == ("Elen i elområde SE3 (Stockholm) har haft en klimatintensitet på i snitt 27 g CO₂e/kWh "
                  "det senaste dygnet (mellan 19 och 38) – mycket låg. Källa: Electricity Maps.")
    assert en == ("Electricity in bidding zone SE3 (Stockholm) averaged 27 gCO₂e/kWh over the last 24 hours "
                  "(range 19–38) – very low. Source: Electricity Maps.")


def test_t1_with_latest_in_local_time():
    f = ZoneFigures("SE-SE4", latest=61, latest_time=datetime(2026, 12, 5, 11, 15), avg_long_term=46)
    _, _, en = texts(f)
    assert en == ("Electricity in bidding zone SE4 (Malmö) has averaged 46 gCO₂e/kWh over the past year – very low "
                  "by European standards. Latest reading: 61 gCO₂e/kWh (2026-12-05 12:15). Source: Electricity Maps.")


def test_missing_data_gives_t0_and_no_numbers():
    for f in (None, ZoneFigures("SE-SE3")):
        tid, sv, en = texts(f)
        assert tid == "T0" and not any(c.isdigit() for c in sv + en)


def test_estimated_suffix():
    _, sv, en = texts(ZoneFigures("SE-SE1", latest=12, is_estimated=True), attribution=False)
    assert sv.endswith("(uppskattat värde)") and en.endswith("(estimated)")


# ---- zones ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("place,lat,lon,zone", [
    ("Luleå", 65.584, 22.154, "SE-SE1"),
    ("Sundsvall", 62.391, 17.307, "SE-SE2"),
    ("Östersund", 63.176, 14.636, "SE-SE2"),
    ("Stockholm", 59.329, 18.069, "SE-SE3"),
    ("Göteborg", 57.709, 11.974, "SE-SE3"),
    ("Visby", 57.634, 18.295, "SE-SE3"),
    ("Malmö", 55.605, 13.004, "SE-SE4"),
    ("Kalmar", 56.663, 16.356, "SE-SE4"),
])
def test_zone_spot_checks(place, lat, lon, zone):
    assert zone_for(lat, lon) == zone, place


def test_outside_sweden_or_no_coordinates_has_no_zone():
    assert zone_for(60.17, 24.94) is None  # Helsinki
    assert zone_for(52.52, 13.40) is None  # Berlin
    assert zone_for(None, None) is None


# ---- a run against a fake API ------------------------------------------------------------------------
@pytest.fixture()
def session():
    engine = make_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as s:
        for i, (lat, lon) in enumerate([(59.33, 18.07), (59.40, 17.95), (55.60, 13.00), (None, None), (60.17, 24.94)]):
            site = Site(match_key=f"k{i}", lat=lat, lon=lon, property_types=[])
            site.listings.append(Listing(url=f"https://example.invalid/{i}", source="t", full_text="", text_hash="",
                                         first_seen=datetime(2026, 1, 1), last_seen=datetime(2026, 1, 1)))
            s.add(site)
        s.commit()
        yield s


class FakeAPI:
    def __init__(self, fail=()):
        self.calls, self.fail = [], set(fail)

    def __call__(self, path, params):
        self.calls.append((path, params["zone"]))
        if params["zone"] in self.fail:
            return 503, None
        base = {"SE-SE3": 20, "SE-SE4": 40}[params["zone"]]
        if path.endswith("latest"):
            return 200, {"zone": params["zone"], "carbonIntensity": base + 5, "datetime": "2026-12-05T11:00:00.000Z",
                         "isEstimated": False}
        hist = [{"carbonIntensity": base + h % 5, "datetime": f"2026-12-05T{h:02d}:00:00.000Z", "isEstimated": False}
                for h in range(10)]
        return 200, {"zone": params["zone"], "history": hist}


def test_run_calls_once_per_zone_and_endpoint(session, tmp_path):
    api = FakeAPI()
    log = carbon_run.run(session, get=api, out=tmp_path / "carbon.csv")
    assert (log.sites, log.zoned, log.failed) == (5, 3, 2)
    assert sorted(api.calls) == [("carbon-intensity/history", "SE-SE3"), ("carbon-intensity/history", "SE-SE4"),
                                 ("carbon-intensity/latest", "SE-SE3"), ("carbon-intensity/latest", "SE-SE4")]
    lines = (tmp_path / "carbon.csv").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 6 and lines[0].startswith("Link,Latitude,Longitude,Geocode quality,Grid zone")
    se3 = next(line for line in lines if line.startswith("https://example.invalid/0"))
    assert ",SE-SE3,Sweden – SE3 (Stockholm),25," in se3 and "averaged 22 gCO₂e/kWh" in se3
    assert "failed" in next(line for line in lines if line.startswith("https://example.invalid/4"))


def test_history_has_no_duplicates_after_two_runs(session):
    carbon_run.run(session, get=FakeAPI())
    carbon_run.run(session, get=FakeAPI())
    assert session.query(CarbonHistory).count() == 20  # 10 hours × 2 zones


def test_failed_zone_keeps_last_values_and_is_stale(session):
    carbon_run.run(session, get=FakeAPI())
    log = carbon_run.run(session, get=FakeAPI(fail={"SE-SE4"}))
    assert log.zones["SE-SE4"]["stale"] is True and log.zones["SE-SE4"]["latest"] == 45
    assert any("SE-SE4" in p for p in log.problems)


def test_no_key_fetches_nothing(session, monkeypatch):
    monkeypatch.setattr(settings, "API_KEY", "")
    monkeypatch.setattr(settings, "API_KEYS", {})
    log = carbon_run.run(session)
    assert log.calls == 0 and "No Electricity Maps key" in log.problems[0]


def test_one_key_per_zone(monkeypatch):
    keys = settings._zone_keys(" SE-SE3:aaa , SE-SE4:bbb,bad")
    assert keys == {"SE-SE3": "aaa", "SE-SE4": "bbb"}
    monkeypatch.setattr(settings, "API_KEYS", keys)
    monkeypatch.setattr(settings, "API_KEY", "fallback")
    assert (settings.key_for("SE-SE3"), settings.key_for("SE-SE1")) == ("aaa", "fallback")
    monkeypatch.setattr(settings, "API_KEY", "")
    assert settings.key_for("SE-SE1") == ""


def test_carbon_is_internal_unless_commercial(client, monkeypatch):
    from app.db import get_session
    from app.main import app
    session = next(app.dependency_overrides[get_session]())
    session.add(ZoneCarbon(zone="SE-SE4", latest=40, stale=False, source="electricitymaps"))
    session.commit()
    assert client.get("/api/carbon/zones").status_code in (401, 403)
    assert all(s["carbon"] is None for s in client.get("/api/sites").json()["items"])
    monkeypatch.setattr(settings, "PLAN", "commercial")
    assert client.get("/api/carbon/zones").status_code == 200


# ---- ENTSO-E source ---------------------------------------------------------------------------------
from app.carbon import entsoe  # noqa: E402

NS = "urn:iec62325.351:tc57wg16:451-6:generationloaddocument:3:0"


def _series(psr, qty, *, start="2026-12-05T00:00Z", end="2026-12-05T03:00Z", res="PT60M", curve="A01",
            consumption=False):
    side = "outBiddingZone_Domain.mRID" if consumption else "inBiddingZone_Domain.mRID"
    pts = "".join(f"<Point><position>{i}</position><quantity>{q}</quantity></Point>" for i, q in qty.items())
    return (f"<TimeSeries><{side}>X</{side}><curveType>{curve}</curveType><MktPSRType><psrType>{psr}</psrType>"
            f"</MktPSRType><Period><timeInterval><start>{start}</start><end>{end}</end></timeInterval>"
            f"<resolution>{res}</resolution>{pts}</Period></TimeSeries>")


def a75(*series):
    return f'<GL_MarketDocument xmlns="{NS}">{"".join(series)}</GL_MarketDocument>'


def test_entsoe_intensity_is_weighted_by_production():
    # hour 0: 900 MW hydro (24) + 100 MW gas (490) = 70.6 g
    xml = a75(_series("B12", {1: 900, 2: 900, 3: 900}), _series("B04", {1: 100, 2: 100, 3: 100}))
    points = entsoe.hourly(xml)
    assert [p["datetime"] for p in points] == ["2026-12-05T00:00:00Z", "2026-12-05T01:00:00Z", "2026-12-05T02:00:00Z"]
    assert points[0]["carbonIntensity"] == 70.6


def test_entsoe_drops_incomplete_hours_and_consumption():
    xml = a75(_series("B12", {1: 1000, 2: 1000, 3: 1000}), _series("B14", {1: 1000, 2: 1000}),
              _series("B10", {1: 5000, 2: 5000, 3: 5000}, consumption=True))
    points = entsoe.hourly(xml)
    assert len(points) == 2 and points[0]["carbonIntensity"] == 18.0  # (24 + 12) / 2; hour 3 lacks nuclear


def test_entsoe_quarter_hours_and_a03_gaps():
    xml = a75(_series("B12", {1: 100, 3: 300}, end="2026-12-05T01:00Z", res="PT15M", curve="A03"))
    assert entsoe.generation(xml) == {datetime(2026, 12, 5, 0): {"B12": (100 + 100 + 300 + 300) / 4}}


def test_entsoe_acknowledgement_means_no_data():
    ack = ('<Acknowledgement_MarketDocument xmlns="urn:x"><Reason><code>999</code>'
           '<text>No matching data found</text></Reason></Acknowledgement_MarketDocument>')
    assert entsoe.error_reason(ack) == "No matching data found"
    assert entsoe.error_reason(a75()) is None


class FakeEntsoe:
    def __init__(self):
        self.calls = []

    def __call__(self, params):
        self.calls.append(params["in_Domain"])
        gas = 100 if params["in_Domain"] == entsoe.EIC["SE-SE4"] else 0
        return 200, a75(_series("B12", {1: 900, 2: 900, 3: 900}), _series("B04", {1: gas, 2: gas, 3: gas}))


def test_entsoe_run_is_public_and_kept_apart(session, monkeypatch):
    monkeypatch.setattr(carbon_run, "utcnow", lambda: datetime(2026, 12, 5, 4))
    api = FakeEntsoe()
    log = carbon_run.run(session, get_text=api, source="entsoe")
    assert len(api.calls) == 2 and log.zones["SE-SE4"]["latest"] == 70.6 and log.zones["SE-SE3"]["latest"] == 24
    assert {h.emission_factor for h in session.query(CarbonHistory)} == {"entsoe-lifecycle"}
    _, sv, en = texts(carbon_run.figures(session.get(ZoneCarbon, "SE-SE3")), source="entsoe")
    assert sv.endswith("Källa: ENTSO-E (egen beräkning).") and en.endswith("Source: ENTSO-E, own calculation.")
    assert settings.public("entsoe") and not settings.public("electricitymaps")


def test_carbon_shows_on_sites_from_entsoe(client, monkeypatch):
    from app.db import get_session
    from app.main import app
    session = next(app.dependency_overrides.get(get_session, get_session)())
    zoned = session.scalars(select(Site).where(Site.lat.is_not(None))).first()
    if zoned is None:
        pytest.skip("no placed site in the test data")
    zoned.grid_zone = "SE-SE3"
    session.add(ZoneCarbon(zone="SE-SE3", latest=24, avg_24h=24, min_24h=20, max_24h=30, stale=False,
                                      source="entsoe", emission_factor="entsoe-lifecycle"))
    session.commit()
    item = client.get(f"/api/sites/{zoned.id}").json()
    assert item["carbon"]["source"] == "entsoe" and item["carbon"]["ci_class"] == "A"
    assert client.get("/api/carbon/zones").status_code == 200
