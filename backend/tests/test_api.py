def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_areas_geojson(client):
    data = client.get("/api/areas").json()
    assert data["type"] == "FeatureCollection"
    assert len(data["features"]) == 13
    scores = [f["properties"]["need_score"] for f in data["features"]]
    assert min(scores) == 0 and max(scores) == 100


def test_ranking_sorted(client):
    rows = client.get("/api/stats/ranking?limit=3").json()
    assert len(rows) == 3
    assert [r["need_score"] for r in rows] == sorted((r["need_score"] for r in rows), reverse=True)


def test_add_reading_and_read_back(client):
    body = {"area_code": "bromma", "period": "2020-01-15", "consumption_kwh": 1000, "source": "test"}
    assert client.post("/api/readings", json=body).status_code == 201
    readings = client.get("/api/areas/bromma/readings").json()
    assert {"period": "2020-01-01", "consumption_kwh": 1000.0, "production_kwh": 0.0, "source": "test"} in readings


def test_unknown_area(client):
    assert client.get("/api/areas/atlantis").status_code == 404


def test_no_cors_headers_by_default(client):
    res = client.get("/api/health", headers={"Origin": "http://elsewhere.example"})
    assert "access-control-allow-origin" not in res.headers
