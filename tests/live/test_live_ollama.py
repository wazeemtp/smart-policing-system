"""LIVE tests against a real Ollama server. Skipped unless SPS_LIVE_OLLAMA_URL is set.

Example (Windows Command Prompt, Ollama running locally with a model installed):
    set SPS_LIVE_OLLAMA_URL=http://127.0.0.1:11434
    set SPS_LIVE_OLLAMA_MODEL=llama3.2:3b
    .venv\\Scripts\\python -m pytest tests\\live -s

These tests check the integration (connection, discovery, streaming chat, structured analysis with
validation). They do not assert answer quality: small models often produce weak or wrong text, which
the application flags instead of trusting. Observations are printed (use -s) and optionally written to
SPS_LIVE_REPORT as JSON.
"""
import json
import os
import time

import pytest

LIVE_URL = os.environ.get("SPS_LIVE_OLLAMA_URL", "").strip()
pytestmark = pytest.mark.skipif(not LIVE_URL, reason="set SPS_LIVE_OLLAMA_URL to run live Ollama tests")

NARRATIVE = ("Yesterday at about 8:30 pm the complainant was walking near the Riverside Market gate when two "
             "unidentified persons on a black scooter snatched a mobile phone from the complainant's hand and drove "
             "towards the bridge. The phone was worth about 15000 rupees. The complainant was not injured but was shaken.")
REPORT = []


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    from app.server import create_app
    app = create_app({"DATA_DIR": tmp_path_factory.mktemp("live"), "TESTING": True})
    client = app.test_client()
    csrf = {"X-CSRF-Token": app.config["CSRF_TOKEN"]}
    assert client.put("/api/settings", json={"ollama.url": LIVE_URL}, headers=csrf).status_code == 200
    models = client.get("/api/llm/models?provider=ollama").get_json()["models"]
    names = [m["name"] for m in models]
    model = os.environ.get("SPS_LIVE_OLLAMA_MODEL") or (names[0] if names else "")
    if not model:
        pytest.skip("live Ollama has no models installed")
    assert client.put("/api/settings", json={"ollama.model": model}, headers=csrf).status_code == 200
    client.post("/api/demo/load", headers=csrf)
    yield {"client": client, "csrf": csrf, "model": model, "models": names}
    path = os.environ.get("SPS_LIVE_REPORT")
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"url": LIVE_URL, "model": model, "results": REPORT}, fh, indent=2)


def test_live_connection_and_discovery(live):
    c = live["client"]
    status = c.get("/api/llm/status").get_json()
    assert status["reachable"] is True, status
    assert status["model_installed"] is True, status
    test = c.post("/api/llm/test", json={"provider": "ollama"}, headers=live["csrf"]).get_json()
    assert test["ok"] is True
    REPORT.append({"test": "discovery", "version": status.get("version"), "models": live["models"]})
    print(f"\nOllama {status.get('version')} models: {live['models']}")


@pytest.mark.parametrize("question", [
    "Which calculated hotspot has the highest incident count?",
    "Summarize the incidents recorded this week.",
])
def test_live_streaming_chat(live, question):
    c = live["client"]
    t0 = time.monotonic()
    r = c.post("/api/ai/chat", json={"question": question}, headers=live["csrf"])
    events = [json.loads(x) for x in r.get_data(as_text=True).splitlines() if x.strip()]
    elapsed = round(time.monotonic() - t0, 1)
    text = "".join(e.get("text", "") for e in events if e["type"] == "delta")
    meta = events[0]
    REPORT.append({"test": "chat", "question": question, "seconds": elapsed, "headline": meta["headline"],
                   "ai_text": text[:1200], "last_event": events[-1]})
    print(f"\nQ: {question}\nComputed: {meta['headline']}\nAI ({elapsed}s): {text[:600]}")
    assert meta["type"] == "meta" and meta["headline"]
    assert events[-1]["type"] == "done", events[-1]
    assert text.strip()


def test_live_structured_analysis(live):
    c = live["client"]
    t0 = time.monotonic()
    r = c.post("/api/ai/analyze", json={"narrative": NARRATIVE}, headers=live["csrf"])
    elapsed = round(time.monotonic() - t0, 1)
    body = r.get_json()
    if r.status_code == 200:
        summary = {k: {"value": v.get("value"), "status": v["status"]} for k, v in body["fields"].items()}
        REPORT.append({"test": "analysis", "seconds": elapsed, "status": 200, "fields": summary,
                       "persons": body["persons"], "property": body["property"], "validation": body["validation"]})
        print(f"\nAnalysis ({elapsed}s): {json.dumps(summary, indent=1)}\nvalidation: {body['validation']}")
        assert body["schema"] == "complaint-analysis/1.0"
        assert set(body["fields"]) == {"summary", "category", "location", "date_time", "priority"}
        assert all(v["status"] in ("extracted", "needs_review", "unknown") for v in body["fields"].values())
    else:
        # A weak model may fail validation; the application must say so instead of inventing a result.
        REPORT.append({"test": "analysis", "seconds": elapsed, "status": r.status_code, "error": body["error"]})
        print(f"\nAnalysis rejected ({elapsed}s): {body['error']['code']}: {body['error']['message']}")
        assert r.status_code == 422 and body["error"]["code"] in ("invalid_output", "empty_output", "refused")
