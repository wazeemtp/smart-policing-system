"""Hotspot engine: known clusters, isolated/invalid/missing points, filters, thresholds, empty input."""
import math

import pytest

from app.hotspots import (
    HotspotParamError,
    compute_hotspots,
    haversine_m,
    intensity_for,
    validate_params,
)

BASE = (12.9716, 77.5946)


def offset(lat, lon, north_m, east_m):
    return lat + north_m / 111320.0, lon + east_m / (111320.0 * math.cos(math.radians(lat)))


def cluster(start_id, n, centre_north, centre_east, spread_m=60, category="theft", when="2026-10-01T10:00"):
    pts = []
    for i in range(n):
        ang = 2 * math.pi * i / n
        lat, lon = offset(BASE[0], BASE[1], centre_north + spread_m * math.cos(ang), centre_east + spread_m * math.sin(ang))
        pts.append({"id": start_id + i, "latitude": lat, "longitude": lon, "category": category, "priority": "medium",
                    "event_time": when, "location_text": f"Cluster at {centre_north},{centre_east}"})
    return pts


def isolated(start_id, n, ring_m=5000):
    pts = []
    for i in range(n):
        ang = 2 * math.pi * i / n
        lat, lon = offset(BASE[0], BASE[1], ring_m * math.cos(ang), ring_m * math.sin(ang))
        pts.append({"id": start_id + i, "latitude": lat, "longitude": lon, "category": "other", "priority": "low",
                    "event_time": "2026-10-02T10:00"})
    return pts


def test_haversine_known_distance():
    lat2, lon2 = offset(*BASE, 1000, 0)
    assert abs(haversine_m(*BASE, lat2, lon2) - 1000) < 2


def test_dbscan_known_clusters_and_isolated_points():
    pts = cluster(1, 20, 0, 0) + cluster(100, 9, 2000, 2000) + cluster(200, 4, -2500, 1500) + isolated(500, 6)
    res = compute_hotspots(pts, {"method": "dbscan", "radius_m": 200, "min_points": 4, "medium_at": 8, "high_at": 15})
    counts = [h["count"] for h in res["hotspots"]]
    assert counts == [20, 9, 4]
    assert [h["intensity"] for h in res["hotspots"]] == ["high", "medium", "low"]
    assert [h["id"] for h in res["hotspots"]] == ["H1", "H2", "H3"]
    assert res["summary"]["isolated_records"] == 6
    assert sorted(res["isolated_ids"]) == list(range(500, 506))
    assert res["summary"]["records_in_hotspots"] == 33
    h1 = res["hotspots"][0]
    assert abs(h1["centroid"]["lat"] - BASE[0]) < 1e-4 and abs(h1["centroid"]["lon"] - BASE[1]) < 1e-4
    assert h1["incident_ids"] == list(range(1, 21))
    assert h1["categories"] == {"theft": 20}
    assert h1["time_window"] == {"first": "2026-10-01T10:00", "last": "2026-10-01T10:00"}
    assert 55 < h1["extent_m"] < 65


def test_cluster_below_min_points_is_not_a_hotspot():
    res = compute_hotspots(cluster(1, 3, 0, 0), {"method": "dbscan", "radius_m": 200, "min_points": 4})
    assert res["hotspots"] == []
    assert res["summary"]["isolated_records"] == 3


def test_invalid_and_missing_coordinates_excluded():
    pts = cluster(1, 5, 0, 0) + [
        {"id": 90, "latitude": None, "longitude": None, "category": "theft"},
        {"id": 91, "latitude": "", "longitude": "", "category": "theft"},
        {"id": 92, "latitude": 95.0, "longitude": 10.0, "category": "theft"},
        {"id": 93, "latitude": 10.0, "longitude": 200.0, "category": "theft"},
        {"id": 94, "latitude": 0, "longitude": 0, "category": "theft"},
        {"id": 95, "latitude": float("nan"), "longitude": 77.0, "category": "theft"},
        {"id": 96, "latitude": "abc", "longitude": 77.0, "category": "theft"},
    ]
    res = compute_hotspots(pts, {"method": "dbscan", "radius_m": 200, "min_points": 4})
    s = res["summary"]
    assert s["missing_coords"] == 2
    assert s["invalid_coords"] == 5
    assert s["records_with_valid_coords"] == 5
    assert res["hotspots"][0]["count"] == 5
    assert all(i < 90 for i in res["hotspots"][0]["incident_ids"])


def test_empty_dataset_returns_valid_empty_result():
    for method in ("dbscan", "grid"):
        res = compute_hotspots([], {"method": method})
        assert res["hotspots"] == []
        assert res["summary"]["hotspot_count"] == 0
        assert res["summary"]["intensity"] == {"high": 0, "medium": 0, "low": 0}
        assert res["rules"] and res["caveats"]


def test_grid_aggregation_counts_cells():
    # 6 points well inside one 1 km cell, 2 points in a distant cell.
    lat0 = (math.floor(BASE[0] / (1000 / 111320.0)) + 0.5) * (1000 / 111320.0)
    dlon = 1000 / (111320.0 * math.cos(math.radians(lat0)))
    lon0 = (math.floor(BASE[1] / dlon) + 0.5) * dlon
    pts = [{"id": i, "latitude": lat0 + (i - 3) * 0.0003, "longitude": lon0, "category": "theft", "priority": "low",
            "event_time": "2026-10-01T10:00"} for i in range(6)]
    pts += [{"id": 50 + i, "latitude": lat0 + 0.05, "longitude": lon0 + 0.05, "category": "assault", "priority": "high",
             "event_time": "2026-10-01T10:00"} for i in range(2)]
    res = compute_hotspots(pts, {"method": "grid", "cell_m": 1000, "min_points": 3, "medium_at": 5, "high_at": 10})
    assert len(res["hotspots"]) == 1
    h = res["hotspots"][0]
    assert h["count"] == 6 and h["geometry"] == "cell" and h["intensity"] == "medium"
    b = h["bounds"]
    assert b["south"] <= lat0 <= b["north"] and b["west"] <= lon0 <= b["east"]
    assert res["summary"]["isolated_records"] == 2


def test_intensity_thresholds_follow_documented_rules():
    p = validate_params({"min_points": 3, "medium_at": 6, "high_at": 10})
    assert intensity_for(2, p) is None
    assert intensity_for(3, p) == "low"
    assert intensity_for(5, p) == "low"
    assert intensity_for(6, p) == "medium"
    assert intensity_for(9, p) == "medium"
    assert intensity_for(10, p) == "high"
    assert "high when count >= 10" in compute_hotspots([], p)["rules"]


def test_parameter_validation():
    with pytest.raises(HotspotParamError):
        validate_params({"method": "kmeans"})
    with pytest.raises(HotspotParamError):
        validate_params({"radius_m": 1})
    with pytest.raises(HotspotParamError):
        validate_params({"min_points": 10, "medium_at": 5})
    with pytest.raises(HotspotParamError):
        validate_params({"cell_m": "abc"})
    assert validate_params({})["method"] == "dbscan"


def test_results_are_deterministic():
    pts = cluster(1, 12, 0, 0) + cluster(50, 12, 3000, 0)
    a = compute_hotspots(pts)
    b = compute_hotspots(list(reversed(pts)))
    assert [(h["count"], h["key"]) for h in a["hotspots"]] == [(h["count"], h["key"]) for h in b["hotspots"]]


def _add(client, csrf, pts, category, day):
    for p in pts:
        r = client.post("/api/incidents", json={"narrative": "Fictional record", "category": category, "latitude": p["latitude"],
                                                 "longitude": p["longitude"], "occurred_at": f"{day}T10:00",
                                                 "reported_at": f"{day}T11:00"}, headers=csrf)
        assert r.status_code == 201


def test_api_filters_change_hotspot_results(client, csrf):
    _add(client, csrf, cluster(1, 6, 0, 0), "theft", "2026-09-10")
    _add(client, csrf, cluster(1, 5, 3000, 3000), "burglary", "2026-10-10")
    client.post("/api/incidents", json={"narrative": "No coordinates", "category": "theft", "reported_at": "2026-10-10T10:00"}, headers=csrf)
    allres = client.get("/api/hotspots?min_points=4&medium_at=5&high_at=6").get_json()
    assert [h["count"] for h in allres["hotspots"]] == [6, 5]
    assert [h["intensity"] for h in allres["hotspots"]] == ["high", "medium"]
    assert allres["summary"]["missing_coords"] == 1
    oct_only = client.get("/api/hotspots?min_points=4&date_from=2026-10-01&date_to=2026-10-31").get_json()
    assert [h["count"] for h in oct_only["hotspots"]] == [5]
    assert oct_only["time_window"] == {"date_from": "2026-10-01", "date_to": "2026-10-31"}
    theft = client.get("/api/hotspots?min_points=4&category=theft").get_json()
    assert [h["count"] for h in theft["hotspots"]] == [6]
    assert theft["hotspots"][0]["categories"] == {"theft": 6}
    summary = client.get("/api/analytics/summary?min_points=4&category=burglary").get_json()
    assert summary["kpis"]["active_hotspots"] == 1
    assert client.get("/api/hotspots?method=bogus").status_code == 400
    # Recalculates after data changes
    _add(client, csrf, cluster(1, 4, -3000, 0), "assault", "2026-10-12")
    after = client.get("/api/hotspots?min_points=4").get_json()
    assert after["summary"]["hotspot_count"] == 3


def test_map_points_only_real_coordinates(client, csrf, make_incident):
    make_incident()
    make_incident(latitude=None, longitude=None)
    r = client.get("/api/map/points").get_json()
    assert r["plotted"] == 1 and r["without_coords"] == 1 and r["total"] == 2
    assert {"id", "ref", "latitude", "longitude", "priority"} <= set(r["points"][0])


def test_engine_with_date_and_category_filters_from_database(app):
    """IncidentFilter + repository + engine: filters change which records reach the computation."""
    from app import incidents as repo
    from app.filters import IncidentFilter
    from app.validation import validate_incident
    db = app.extensions["sps"].db
    old_theft = cluster(0, 6, 0, 0, category="theft", when="2026-01-10T10:00")
    new_assault = cluster(0, 5, 3000, 0, category="assault", when="2026-09-10T10:00")
    with db.transaction() as conn:
        for p in old_theft + new_assault:
            repo.insert(conn, validate_incident({"narrative": "Fictional", "category": p["category"], "priority": "medium",
                               "occurred_at": p["event_time"], "latitude": p["latitude"], "longitude": p["longitude"],
                               "location_text": p["location_text"]}), source="user")
    params = {"method": "dbscan", "radius_m": 200, "min_points": 4, "medium_at": 6, "high_at": 10}

    def run(**args):
        return compute_hotspots(repo.points(db, IncidentFilter.from_args(args)), params)

    everything = run()
    assert sorted(h["count"] for h in everything["hotspots"]) == [5, 6]
    only_assault = run(category="assault")
    assert [h["count"] for h in only_assault["hotspots"]] == [5]
    assert only_assault["hotspots"][0]["categories"] == {"assault": 5}
    since_june = run(date_from="2026-06-01")
    assert [h["count"] for h in since_june["hotspots"]] == [5]
    before_june = run(date_to="2026-05-31")
    assert [h["count"] for h in before_june["hotspots"]] == [6]
    assert before_june["hotspots"][0]["intensity"] == "medium"
    assert run(date_from="2027-01-01")["hotspots"] == []
