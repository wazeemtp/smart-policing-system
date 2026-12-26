"""CSV/JSON import with mapping and row validation, export, and synthetic demo data handling."""
import csv
import io
import json
from pathlib import Path


def preview(client, csrf, name, content):
    data = {"file": (io.BytesIO(content.encode("utf-8")), name)}
    r = client.post("/api/import/preview", data=data, headers=csrf, content_type="multipart/form-data")
    return r


CSV = """case_id,description,type,date,lat,lng,severity
EXT-1,Fictional phone theft at a bus stop,theft,2026-10-01 10:00,12.97,77.59,high
EXT-2,Fictional scooter stolen outside a shop,Vehicle theft,2026-10-02 11:30,12.98,77.60,medium
EXT-3,,theft,2026-10-03 09:00,12.97,77.59,low
EXT-4,Fictional dispute with bad coordinates,assault,2026-10-04 09:00,123,77.59,low
EXT-5,Fictional record with unknown category,spaceship,2026-10-05 09:00,,,low
EXT-6,Fictional record without coordinates,burglary,2026-10-06 09:00,,,
"""


def test_csv_import_with_mapping_and_row_errors(client, csrf):
    r = preview(client, csrf, "records.csv", CSV)
    assert r.status_code == 200, r.get_json()
    p = r.get_json()
    assert p["row_count"] == 6
    assert p["suggested_mapping"]["narrative"] == "description"
    assert p["suggested_mapping"]["latitude"] == "lat" and p["suggested_mapping"]["longitude"] == "lng"
    mapping = {"narrative": "description", "category": "type", "occurred_at": "date", "latitude": "lat",
               "longitude": "lng", "priority": "severity", "external_ref": "case_id"}
    dry = client.post("/api/import/commit", json={"token": p["token"], "mapping": mapping, "dry_run": True}, headers=csrf).get_json()
    assert dry["dry_run"] is True and dry["valid_rows"] == 3 and dry["rejected_rows"] == 3 and dry["imported"] == 0
    rejected = {e["row"]: e["errors"] for e in dry["errors"]}
    assert "narrative" in rejected[3] and "latitude" in rejected[4] and "category" in rejected[5]
    assert client.get("/api/incidents").get_json()["total"] == 0
    res = client.post("/api/import/commit", json={"token": p["token"], "mapping": mapping}, headers=csrf).get_json()
    assert res["imported"] == 3
    items = client.get("/api/incidents?source=import").get_json()["items"]
    assert len(items) == 3
    assert {i["external_ref"] for i in items} == {"EXT-1", "EXT-2", "EXT-6"}
    assert all(i["source_detail"].startswith("Import #") for i in items)
    ext6 = next(i for i in items if i["external_ref"] == "EXT-6")
    assert ext6["priority"] == "unassessed" and ext6["has_coords"] is False
    # Same file again: duplicates are rejected, not silently re-imported.
    p2 = preview(client, csrf, "records.csv", CSV).get_json()
    again = client.post("/api/import/commit", json={"token": p2["token"], "mapping": mapping}, headers=csrf).get_json()
    assert again["imported"] == 0
    assert sum("Duplicate" in json.dumps(e) for e in again["errors"]) == 3


def test_json_import_and_mapping_validation(client, csrf):
    payload = json.dumps({"incidents": [
        {"narrative": "Fictional vandalism of a bench", "category": "vandalism", "latitude": 12.9, "longitude": 77.5},
        {"narrative": "Fictional missing bicycle", "category": "theft"},
    ]})
    p = preview(client, csrf, "data.json", payload).get_json()
    assert p["file_type"] == "json" and p["row_count"] == 2
    bad = client.post("/api/import/commit", json={"token": p["token"], "mapping": {"narrative": "narrative"}}, headers=csrf)
    assert bad.status_code == 422 and "category" in bad.get_json()["error"]["message"]
    bad = client.post("/api/import/commit", json={"token": p["token"], "mapping": {"narrative": "nope", "category": "category"}}, headers=csrf)
    assert bad.status_code == 422
    bad = client.post("/api/import/commit", json={"token": p["token"], "mapping": {"source": "narrative", "narrative": "narrative", "category": "category"}}, headers=csrf)
    assert bad.status_code == 422
    ok = client.post("/api/import/commit", json={"token": p["token"], "mapping": p["suggested_mapping"]}, headers=csrf).get_json()
    assert ok["imported"] == 2
    assert client.post("/api/import/commit", json={"token": "expired", "mapping": {}}, headers=csrf).status_code == 422


def test_malformed_files_reported(client, csrf):
    assert preview(client, csrf, "x.json", "{not json").status_code == 422
    assert preview(client, csrf, "x.json", '{"a": 1}').status_code == 422
    assert preview(client, csrf, "x.csv", "narrative,category\n").status_code == 422
    r = client.post("/api/import/preview", data={}, headers=csrf, content_type="multipart/form-data")
    assert r.status_code == 400


def test_upload_filename_is_never_used_as_a_path(client, csrf, data_dir):
    r = preview(client, csrf, "../../evil.csv", "narrative,category\nFictional,theft\n")
    assert r.status_code == 200
    assert ".." not in r.get_json()["label"] or "/" not in r.get_json()["label"]
    assert not (data_dir.parent.parent / "evil.csv").exists()


def test_export_csv_and_json(client, csrf, make_incident):
    a = make_incident(narrative="=HYPERLINK(\"http://x\") fictional", category="theft")
    make_incident(category="assault", priority="high")
    r = client.get("/api/export?format=csv")
    assert r.status_code == 200 and r.headers["Content-Type"] == "text/csv; charset=utf-8"
    assert "attachment" in r.headers["Content-Disposition"]
    text = r.get_data(as_text=True).lstrip("﻿")
    rows = list(csv.DictReader(io.StringIO(text)))
    assert len(rows) == 2
    exported = next(x for x in rows if x["ref"] == a["ref"])
    assert exported["narrative"].startswith("'=")   # formula injection neutralised
    r = client.get(f"/api/export?format=json&ids={a['id']}")
    data = json.loads(r.get_data(as_text=True))
    assert data["count"] == 1 and data["incidents"][0]["ref"] == a["ref"]
    r = client.get("/api/export?format=json&priority=high")
    assert json.loads(r.get_data(as_text=True))["count"] == 1
    assert client.get("/api/export?format=xml").status_code == 400


def test_export_then_reimport_roundtrip(client, csrf, make_incident):
    make_incident(external_ref="RT-1")
    exported = client.get("/api/export?format=json").get_data(as_text=True)
    client.delete("/api/incidents/1?confirm=yes", headers=csrf)
    p = preview(client, csrf, "export.json", exported).get_json()
    res = client.post("/api/import/commit", json={"token": p["token"], "mapping": p["suggested_mapping"]}, headers=csrf).get_json()
    assert res["imported"] == 1
    assert client.get("/api/incidents").get_json()["items"][0]["external_ref"] == "RT-1"


def test_demo_data_never_touches_user_records(client, csrf, make_incident):
    mine = make_incident(narrative="My own fictional record")
    r = client.post("/api/demo/load", headers=csrf).get_json()
    assert r["status"] == "loaded" and r["inserted"] > 100
    total = client.get("/api/incidents").get_json()["total"]
    assert total == r["inserted"] + 1
    assert client.post("/api/demo/load", headers=csrf).get_json()["status"] == "already_loaded"
    assert client.get("/api/incidents").get_json()["total"] == total
    reset = client.post("/api/demo/reset", headers=csrf).get_json()
    assert reset["removed"] == r["inserted"] and reset["inserted"] == r["inserted"]
    assert client.get(f"/api/incidents/{mine['id']}").get_json()["narrative"] == "My own fictional record"
    removed = client.post("/api/demo/remove", headers=csrf).get_json()["removed"]
    assert removed == r["inserted"]
    assert client.get("/api/incidents").get_json()["total"] == 1


def test_demo_dataset_shape(client, csrf):
    client.post("/api/demo/load", headers=csrf)
    items = client.get("/api/incidents?limit=500").get_json()["items"]
    assert all(i["source"] == "demo" and i["ref"].startswith("DEMO-") for i in items)
    assert all("SYNTHETIC DEMO DATA" in i["source_detail"] for i in items)
    assert len({i["category"] for i in items}) >= 8
    assert {i["priority"] for i in items} >= {"high", "medium", "low"}
    assert {i["status"] for i in items} == {"new", "under_review", "verified", "closed"}
    assert sum(1 for i in items if not i["has_coords"]) >= 10
    hs = client.get("/api/hotspots").get_json()
    assert hs["summary"]["hotspot_count"] >= 4
    assert hs["summary"]["isolated_records"] >= 10
    assert {h["intensity"] for h in hs["hotspots"]} == {"high", "medium", "low"}
    days = {i["event_time"][:10] for i in items}
    assert len(days) > 30


def test_shipped_sample_file_imports_with_one_rejected_row(client, csrf):
    sample = (Path(__file__).resolve().parents[1] / "sample_data" / "sample_import.csv").read_text(encoding="utf-8")
    p = preview(client, csrf, "sample_import.csv", sample).get_json()
    mapping = {k: v for k, v in p["suggested_mapping"].items() if v}
    assert mapping["narrative"] == "description" and mapping["category"] == "type"
    res = client.post("/api/import/commit", json={"token": p["token"], "mapping": mapping}, headers=csrf).get_json()
    assert res["imported"] == 5 and res["rejected_rows"] == 1 and "latitude" in res["errors"][0]["errors"]
    items = client.get("/api/incidents?source=import").get_json()["items"]
    assert sum(1 for i in items if i["has_coords"]) == 4
