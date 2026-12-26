"""End-to-end API workflows not covered elsewhere: status/delete, FIR drafts, provider status, restarts."""
from app.server import create_app
from tests.conftest import set_settings
from tests.fakes import install_ollama


def test_status_update_only_accepts_status(client, csrf, make_incident):
    inc = make_incident()
    r = client.patch(f"/api/incidents/{inc['id']}/status", json={"status": "verified"}, headers=csrf)
    assert r.status_code == 200 and r.get_json()["status"] == "verified"
    r = client.patch(f"/api/incidents/{inc['id']}/status", json={"status": "verified", "priority": "high"}, headers=csrf)
    assert r.status_code == 422
    r = client.patch(f"/api/incidents/{inc['id']}/status", json={"status": "bogus"}, headers=csrf)
    assert r.status_code == 422 and "status" in r.get_json()["error"]["fields"]


def test_delete_requires_confirmation(client, csrf, make_incident):
    inc = make_incident()
    r = client.delete(f"/api/incidents/{inc['id']}", headers=csrf)
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "confirmation_required"
    assert client.get(f"/api/incidents/{inc['id']}").status_code == 200
    r = client.delete(f"/api/incidents/{inc['id']}?confirm=yes", headers=csrf)
    assert r.status_code == 200 and r.get_json()["ref"] == inc["ref"]
    assert client.get(f"/api/incidents/{inc['id']}").status_code == 404
    assert client.delete(f"/api/incidents/{inc['id']}?confirm=yes", headers=csrf).status_code == 404


def test_fir_draft_rejects_official_identifiers(client, csrf, make_incident):
    inc = make_incident()
    info = client.get(f"/api/fir/{inc['id']}").get_json()
    assert info["disclaimer"] == "ACADEMIC FIR-STYLE DRAFT — NOT AN OFFICIALLY REGISTERED FIR."
    # Official identifiers are not editable draft fields at all.
    for official in ("fir_no", "police_station", "gd_entry", "act_sections", "court_despatch"):
        assert official not in info["fields"]
        r = client.put(f"/api/fir/{inc['id']}", json={official: "123"}, headers=csrf)
        assert r.status_code == 422
    r = client.put(f"/api/fir/{inc['id']}", json={"info_type": "telepathic"}, headers=csrf)
    assert r.status_code == 422
    r = client.put(f"/api/fir/{inc['id']}", json={"info_type": "Written", "complainant_name": "A. Fictional"},
                   headers=csrf)
    assert r.status_code == 200 and r.get_json()["draft"]["data"]["info_type"] == "written"
    assert client.put("/api/fir/999999", json={"info_type": "oral"}, headers=csrf).status_code == 404


def test_fir_print_page_escapes_narrative_and_keeps_disclaimer(client, make_incident):
    inc = make_incident(narrative="<script>alert(1)</script> fictional narrative text")
    html = client.get(f"/fir/{inc['id']}").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html
    assert html.count("ACADEMIC FIR-STYLE DRAFT — NOT AN OFFICIALLY REGISTERED FIR.") >= 2
    assert client.get("/fir/999999").status_code == 404


def test_llm_status_without_model_and_when_unreachable(client, csrf, fake):
    install_ollama(fake, models=("tinyllama:latest",))
    set_settings(client, csrf, {"ollama.url": fake.url})
    st = client.get("/api/llm/status").get_json()
    assert st["reachable"] is True and st["kind"] == "local"
    assert st["model_installed"] is False and "No model selected" in st["error"]
    set_settings(client, csrf, {"ollama.model": "tinyllama"})   # bare name resolves to :latest
    assert client.get("/api/llm/status").get_json()["model_installed"] is True
    set_settings(client, csrf, {"ollama.url": "http://127.0.0.1:9"})
    st = client.get("/api/llm/status").get_json()
    assert st["reachable"] is False and st["error"]
    assert client.get("/api/health").status_code == 200


def test_settings_and_records_survive_restart(data_dir):
    app1 = create_app({"DATA_DIR": data_dir, "TESTING": True})
    c1, h1 = app1.test_client(), {"X-CSRF-Token": app1.config["CSRF_TOKEN"]}
    assert c1.put("/api/settings", json={"ai.timeout_s": 90, "hotspot.params": {"method": "grid", "cell_m": 400,
                  "min_points": 3, "medium_at": 6, "high_at": 12, "radius_m": 250}}, headers=h1).status_code == 200
    c1.post("/api/demo/load", headers=h1)
    demo_total = c1.get("/api/incidents?source=demo&limit=1").get_json()["total"]
    app1.extensions["sps"].db.close_thread_connection()

    app2 = create_app({"DATA_DIR": data_dir, "TESTING": True})
    c2 = app2.test_client()
    settings = c2.get("/api/settings").get_json()["settings"]
    assert settings["ai.timeout_s"] == 90 and settings["hotspot.params"]["method"] == "grid"
    assert c2.get("/api/incidents?source=demo&limit=1").get_json()["total"] == demo_total > 0
    # a new process gets a new CSRF token; the old one is rejected
    assert app2.config["CSRF_TOKEN"] != app1.config["CSRF_TOKEN"]
    assert c2.post("/api/demo/remove", headers=h1).status_code == 403
    app2.extensions["sps"].db.close_thread_connection()


def test_demo_reset_and_remove_keep_user_and_imported_records(client, csrf, make_incident):
    mine = make_incident(narrative="User-created fictional record")
    client.post("/api/demo/load", headers=csrf)
    again = client.post("/api/demo/load", headers=csrf).get_json()
    assert again["status"] == "already_loaded" and again["inserted"] == 0
    assert client.post("/api/demo/reset", headers=csrf).status_code == 200
    assert client.post("/api/demo/remove", headers=csrf).get_json()["removed"] > 0
    assert client.get(f"/api/incidents/{mine['id']}").get_json()["narrative"] == "User-created fictional record"
    assert client.get("/api/incidents").get_json()["total"] == 1


def test_meta_exposes_labels_and_no_secrets(client, csrf):
    client.post("/api/settings/secret", json={"provider": "openai", "api_key": "sk-test-SECRET-123456789"}, headers=csrf)
    meta = client.get("/api/meta").get_data(as_text=True)
    settings = client.get("/api/settings").get_data(as_text=True)
    for body in (meta, settings, client.get("/api/health").get_data(as_text=True)):
        assert "sk-test-SECRET-123456789" not in body
    assert "SYNTHETIC DEMO DATA — NOT REAL POLICE RECORDS." in meta


def test_config_examples_match_application_defaults():
    import json
    from pathlib import Path

    from app.settings_store import SECRET_ENV, defaults
    root = Path(__file__).resolve().parent.parent
    example = json.loads((root / "config" / "settings.example.json").read_text(encoding="utf-8"))
    example.pop("_comment")
    actual = defaults()
    for key, value in example.items():
        assert actual[key] == value, key
    secrets_example = json.loads((root / "config" / "secrets.example.json").read_text(encoding="utf-8"))
    assert set(secrets_example) - {"_comment"} == set(SECRET_ENV)
    assert all(v == "replace-with-your-key" for k, v in secrets_example.items() if k != "_comment")


def test_agent_guides_are_identical():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    assert (root / "CLAUDE.md").read_bytes() == (root / "AGENTS.md").read_bytes()
