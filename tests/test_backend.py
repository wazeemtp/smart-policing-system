"""Backend: startup, persistence, CRUD, validation, security and error handling."""

from app.server import create_app


def test_startup_and_index(client):
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "SMART POLICING SYSTEM" in html
    assert 'name="csrf-token"' in html
    assert resp.headers["Content-Security-Policy"].startswith("default-src 'self'")
    assert resp.headers["X-Content-Type-Options"] == "nosniff"


def test_static_js_served_as_javascript(client):
    resp = client.get("/static/js/main.js")
    assert resp.status_code == 200
    assert resp.mimetype == "application/javascript"


def test_health_reports_components_without_secrets(client, app):
    app.extensions["sps"].secrets.set("anthropic", "sk-ant-test-secret-value-1234")
    resp = client.get("/api/health")
    data = resp.get_json()
    assert resp.status_code == 200
    assert data["app_id"] == "smart-policing-system"
    assert data["components"]["database"]["ok"] is True
    assert data["components"]["llm"]["provider"] == "ollama"
    assert "sk-ant-test-secret-value-1234" not in resp.get_data(as_text=True)


def test_health_when_ollama_unreachable(client, csrf):
    client.put("/api/settings", json={"ollama.url": "http://127.0.0.1:9"}, headers=csrf)
    data = client.get("/api/health").get_json()
    assert data["status"] == "ok"
    assert data["components"]["llm"]["reachable"] is False
    assert "Cannot connect" in data["components"]["llm"]["error"] or "timed out" in data["components"]["llm"]["error"]


def test_database_initialised_and_persistent(data_dir, csrf):
    app1 = create_app({"DATA_DIR": data_dir, "TESTING": True})
    c1 = app1.test_client()
    h1 = {"X-CSRF-Token": app1.config["CSRF_TOKEN"]}
    created = c1.post("/api/incidents", json={"narrative": "Persisted fictional record", "category": "theft"}, headers=h1).get_json()
    c1.put("/api/settings", json={"ollama.model": "tinyllama:latest"}, headers=h1)
    app1.extensions["sps"].db.close_thread_connection()
    app2 = create_app({"DATA_DIR": data_dir, "TESTING": True})
    c2 = app2.test_client()
    got = c2.get(f"/api/incidents/{created['id']}").get_json()
    assert got["narrative"] == "Persisted fictional record"
    assert c2.get("/api/settings").get_json()["settings"]["ollama.model"] == "tinyllama:latest"
    assert app2.extensions["sps"].db.schema_version() == 1
    assert (data_dir / "smart_policing.db").exists()


def test_crud_roundtrip(client, csrf, make_incident):
    inc = make_incident(occurred_at="2026-10-01T10:00", reported_at="2026-10-01T12:30")
    assert inc["ref"].startswith("INC-")
    assert inc["source"] == "user"
    assert inc["status"] == "new"
    assert inc["has_coords"] is True
    r = client.patch(f"/api/incidents/{inc['id']}", json={"priority": "high", "location_text": "Updated (fictional)"}, headers=csrf)
    assert r.status_code == 200
    assert r.get_json()["priority"] == "high"
    assert r.get_json()["updated_at"] >= inc["updated_at"]
    r = client.patch(f"/api/incidents/{inc['id']}/status", json={"status": "verified"}, headers=csrf)
    assert r.get_json()["status"] == "verified"
    r = client.patch(f"/api/incidents/{inc['id']}", json={"latitude": None, "longitude": None}, headers=csrf)
    assert r.get_json()["has_coords"] is False
    assert client.delete(f"/api/incidents/{inc['id']}", headers=csrf).status_code == 400  # needs confirm
    assert client.delete(f"/api/incidents/{inc['id']}?confirm=yes", headers=csrf).status_code == 200
    assert client.get(f"/api/incidents/{inc['id']}").status_code == 404


def test_list_filters_search_and_paging(client, csrf, make_incident):
    make_incident(category="theft", priority="high", occurred_at="2026-09-01T10:00", reported_at="2026-09-01T11:00")
    make_incident(category="assault", priority="low", narrative="Fictional scuffle at the depot",
                  occurred_at="2026-10-05T10:00", reported_at="2026-10-05T11:00")
    make_incident(category="theft", priority="low", latitude=None, longitude=None, reported_at="2026-10-06T09:00")
    assert client.get("/api/incidents").get_json()["total"] == 3
    assert client.get("/api/incidents?category=theft").get_json()["total"] == 2
    assert client.get("/api/incidents?priority=high").get_json()["total"] == 1
    assert client.get("/api/incidents?q=scuffle").get_json()["total"] == 1
    assert client.get("/api/incidents?date_from=2026-10-01&date_to=2026-10-31").get_json()["total"] == 2
    assert client.get("/api/incidents?has_coords=no").get_json()["total"] == 1
    page = client.get("/api/incidents?limit=2&offset=2").get_json()
    assert page["total"] == 3 and len(page["items"]) == 1
    assert client.get("/api/incidents?category=nope").status_code == 400
    assert client.get("/api/incidents?date_from=2026-12-01&date_to=2026-01-01").status_code == 400


def test_sql_injection_is_inert(client, make_incident):
    make_incident()
    for q in ["' OR 1=1 --", "%' ; DROP TABLE incidents; --", "\\%_"]:
        r = client.get("/api/incidents", query_string={"q": q})
        assert r.status_code == 200
        assert r.get_json()["total"] == 0
    assert client.get("/api/incidents").get_json()["total"] == 1
    assert client.get("/api/incidents?sort=ref;DROP TABLE incidents").status_code == 200  # unknown sort ignored
    assert client.get("/api/incidents").get_json()["total"] == 1


def test_validation_errors(client, csrf):
    cases = [
        ({"narrative": "", "category": "theft"}, "narrative"),
        ({"narrative": "x", "category": "spaceship"}, "category"),
        ({"narrative": "x", "category": "theft", "latitude": 95, "longitude": 10}, "latitude"),
        ({"narrative": "x", "category": "theft", "latitude": 10, "longitude": -181}, "longitude"),
        ({"narrative": "x", "category": "theft", "latitude": 10}, "longitude"),
        ({"narrative": "x", "category": "theft", "latitude": 0, "longitude": 0}, "latitude"),
        ({"narrative": "x", "category": "theft", "latitude": "abc", "longitude": 1}, "latitude"),
        ({"narrative": "x", "category": "theft", "occurred_at": "yesterday"}, "occurred_at"),
        ({"narrative": "x", "category": "theft", "occurred_at": "2099-01-01T10:00"}, "occurred_at"),
        ({"narrative": "x", "category": "theft", "occurred_at": "2026-10-02T10:00", "reported_at": "2026-10-01T10:00"}, "occurred_at"),
        ({"narrative": "x" * 8001, "category": "theft"}, "narrative"),
        ({"narrative": "x", "category": "theft", "source": "demo"}, "_"),
        ({"narrative": "x", "category": "theft", "priority": "urgent"}, "priority"),
    ]
    for payload, field in cases:
        r = client.post("/api/incidents", json=payload, headers=csrf)
        assert r.status_code == 422, payload
        assert field in r.get_json()["error"]["fields"], (payload, r.get_json())
    r = client.post("/api/incidents", data="not json", headers={**csrf, "Content-Type": "application/json"})
    assert r.status_code == 422


def test_html_is_stored_verbatim_and_returned_as_json(client, make_incident):
    inc = make_incident(narrative="<script>alert(1)</script> fictional")
    r = client.get(f"/api/incidents/{inc['id']}")
    assert r.mimetype == "application/json"
    assert r.get_json()["narrative"] == "<script>alert(1)</script> fictional"


def test_csrf_and_origin_protection(client, csrf):
    payload = {"narrative": "x", "category": "theft"}
    assert client.post("/api/incidents", json=payload).status_code == 403
    assert client.post("/api/incidents", json=payload, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    r = client.post("/api/incidents", json=payload, headers={**csrf, "Origin": "http://evil.example"})
    assert r.status_code == 403
    assert client.post("/api/incidents", json=payload, headers={**csrf, "Origin": "http://localhost"}).status_code == 201


def test_host_header_allow_list(client):
    assert client.get("/api/health", headers={"Host": "attacker.example"}).status_code == 400
    assert client.get("/api/health", headers={"Host": "127.0.0.1:8000"}).status_code == 200


def test_no_cors_headers(client):
    r = client.get("/api/health", headers={"Origin": "http://evil.example"})
    assert "Access-Control-Allow-Origin" not in r.headers


def test_oversized_request_rejected(client, csrf):
    big = b"x" * (7 * 1024 * 1024)
    r = client.post("/api/import/preview", data={"file": (__import__("io").BytesIO(big), "big.csv")}, headers=csrf,
                    content_type="multipart/form-data")
    assert r.status_code == 413
    assert r.get_json()["error"]["code"] == "too_large"


def test_errors_are_json_without_stack_traces(client, app):
    @app.get("/api/boom")
    def boom():
        raise RuntimeError("secret internal detail")

    r = client.get("/api/does-not-exist")
    assert r.status_code == 404 and r.get_json()["error"]["code"] == "not_found"
    r = client.put("/api/health")
    assert r.status_code in (403, 405)
    r = client.get("/api/boom")
    assert r.status_code == 500
    body = r.get_data(as_text=True)
    assert "secret internal detail" not in body and "Traceback" not in body


def test_meta_endpoint(client):
    meta = client.get("/api/meta").get_json()
    assert "theft" in meta["categories"]
    assert meta["fir_disclaimer"] == "ACADEMIC FIR-STYLE DRAFT — NOT AN OFFICIALLY REGISTERED FIR."
    assert meta["demo_label"] == "SYNTHETIC DEMO DATA — NOT REAL POLICE RECORDS."
    assert meta["active_provider"]["provider"] == "ollama"
    assert meta["active_provider"]["base_url"] == "http://127.0.0.1:11434"


def test_settings_validation_and_persistence(client, csrf):
    r = client.put("/api/settings", json={"ollama.url": "ftp://x"}, headers=csrf)
    assert r.status_code == 422
    r = client.put("/api/settings", json={"no.such": 1}, headers=csrf)
    assert r.status_code == 422
    r = client.put("/api/settings", json={"ai.timeout_s": 5}, headers=csrf)
    assert r.status_code == 422
    r = client.put("/api/settings", json={"map.tile_url": "https://tiles.example/{z}/{x}.png"}, headers=csrf)
    assert r.status_code == 422
    r = client.put("/api/settings", json={"hotspot.params": {"min_points": 10, "medium_at": 5, "high_at": 20}}, headers=csrf)
    assert r.status_code == 422
    r = client.put("/api/settings", json={"ai.timeout_s": 60, "ollama.model": "llama3.2:3b"}, headers=csrf)
    assert r.status_code == 200
    s = client.get("/api/settings").get_json()["settings"]
    assert s["ai.timeout_s"] == 60 and s["ollama.model"] == "llama3.2:3b"


def test_backup_download(client, make_incident):
    make_incident()
    r = client.get("/api/backup")
    assert r.status_code == 200
    assert r.data[:16] == b"SQLite format 3\x00"
    r.close()


def test_fir_view_renders_blank_official_fields(client, csrf, make_incident):
    inc = make_incident(narrative="Fictional <b>narrative</b> text.", occurred_at="2026-10-01T21:15",
                        reported_at="2026-10-02T09:00")
    html = client.get(f"/fir/{inc['id']}").get_data(as_text=True)
    assert "ACADEMIC FIR-STYLE DRAFT — NOT AN OFFICIALLY REGISTERED FIR." in html
    assert "FIRST INFORMATION REPORT" in html
    assert "Bharatiya Nagarik Suraksha Sanhita" in html
    assert "Fictional &lt;b&gt;narrative&lt;/b&gt; text." in html   # escaped, verbatim
    assert "<b>narrative</b>" not in html
    assert "01/10/2026" in html and "21:15" in html
    for n in range(1, 16):
        assert f'<span class="no">{n}</span>' in html
    r = client.put(f"/api/fir/{inc['id']}", json={"complainant_name": "Test Person (synthetic)", "info_type": "oral"}, headers=csrf)
    assert r.status_code == 200
    html = client.get(f"/fir/{inc['id']}").get_data(as_text=True)
    assert "Test Person (synthetic)" in html
    assert client.put(f"/api/fir/{inc['id']}", json={"fir_number": "123"}, headers=csrf).status_code == 422
    assert client.put(f"/api/fir/{inc['id']}", json={"info_type": "email"}, headers=csrf).status_code == 422
    assert client.get("/fir/99999").status_code == 404


def test_analytics_summary(client, make_incident):
    make_incident(priority="high", occurred_at="2026-10-10T10:00", reported_at="2026-10-10T10:00")
    make_incident(priority="low", status="closed", occurred_at="2026-10-11T10:00", reported_at="2026-10-11T10:00")
    make_incident(priority="low", latitude=None, longitude=None, occurred_at="2026-09-05T10:00", reported_at="2026-09-05T10:00")
    s = client.get("/api/analytics/summary?date_from=2026-10-01&date_to=2026-10-31").get_json()
    assert s["kpis"]["total"] == 2
    assert s["kpis"]["high_priority"] == 1
    assert s["kpis"]["requires_review"] == 1
    assert s["comparison"]["current"]["count"] == 2
    assert s["comparison"]["previous"] == {"from": "2026-08-31", "to": "2026-09-30", "count": 1}
    assert s["comparison"]["change"] == 1 and s["comparison"]["change_pct"] == 100.0
    assert sum(p["count"] for p in s["timeseries"]["points"]) == 2
    assert s["database_total"] == 3
    assert {c["key"]: c["count"] for c in s["by_priority"]}["high"] == 1
