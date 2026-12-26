"""Ollama integration against a mocked HTTP server (deterministic; no real model needed)."""
import json
import time

import pytest

from app.complaint_analysis import (
    AnalysisError,
    extract_json_object,
    validate_model_output,
)
from app.llm.base import LLMError, ProviderConfig
from app.llm.ollama import OllamaProvider, parse_tags
from tests.conftest import set_settings
from tests.fakes import install_ollama, ollama_tags

NARRATIVE = ("Yesterday at about 8:30 pm the complainant was walking near the Riverside Market gate when two "
             "unidentified persons on a black scooter snatched a mobile phone from the complainant's hand. "
             "The phone was worth about 15000 rupees. The complainant was not injured.")

GOOD = {
    "summary": "Two unidentified persons on a scooter snatched the complainant's mobile phone near the market gate.",
    "category": "robbery",
    "location": "near the Riverside Market gate",
    "date_time": "Yesterday at about 8:30 pm",
    "persons": [{"role": "complainant", "description": "walking near the market gate"},
                {"role": "unidentified persons", "description": "two persons on a black scooter"}],
    "property": [{"item": "mobile phone", "value": "15000 rupees"}],
    "priority": "medium",
    "priority_reason": "Property snatched, no injury",
    "missing_information": ["Exact address"],
    "uncertain_statements": [],
    "evidence": {"summary": "snatched a mobile phone", "category": "snatched a mobile phone from the complainant's hand",
                 "location": "near the Riverside Market gate", "date_time": "Yesterday at about 8:30 pm",
                 "priority": "The complainant was not injured"},
}


def provider(url, model="tinyllama:latest", timeout=5):
    return OllamaProvider(ProviderConfig(provider="ollama", base_url=url, model=model, timeout_s=timeout))


def test_model_discovery_parsing():
    models = parse_tags(ollama_tags("tinyllama:latest", "llama3.2:3b"))
    assert [m["name"] for m in models] == ["llama3.2:3b", "tinyllama:latest"]
    assert models[0]["parameter_size"] == "1B"
    assert parse_tags({"models": []}) == []
    assert parse_tags({"models": [{"name": "x"}, {"bad": 1}, "junk"]})[0]["name"] == "x"
    with pytest.raises(LLMError):
        parse_tags({"unexpected": True})


def test_discovery_and_selection_via_api(client, csrf, fake):
    install_ollama(fake, models=("tinyllama:latest", "qwen2.5:1.5b"))
    set_settings(client, csrf, {"ollama.url": fake.url})
    r = client.get("/api/llm/models?provider=ollama").get_json()
    assert r["count"] == 2
    status = client.get("/api/llm/status").get_json()
    assert status["reachable"] is True and "No model selected" in status["error"]
    set_settings(client, csrf, {"ollama.model": "qwen2.5:1.5b"})
    status = client.get("/api/llm/status").get_json()
    assert status["model_installed"] is True and status["error"] is None and status["kind"] == "local"
    set_settings(client, csrf, {"ollama.model": "not-installed:7b"})
    status = client.get("/api/llm/status").get_json()
    assert status["model_installed"] is False and "not installed" in status["error"]
    test = client.post("/api/llm/test", json={"provider": "ollama"}, headers=csrf).get_json()
    assert test["ok"] is True and test["model_listed"] is False


def test_connection_failure_is_reported(client, csrf):
    set_settings(client, csrf, {"ollama.url": "http://127.0.0.1:9", "ollama.model": "tinyllama:latest"})
    status = client.get("/api/llm/status").get_json()
    assert status["reachable"] is False and "Cannot connect" in status["error"]
    r = client.get("/api/llm/models?provider=ollama")
    assert r.status_code == 502 and r.get_json()["error"]["code"] == "unreachable"
    test = client.post("/api/llm/test", json={"provider": "ollama"}, headers=csrf).get_json()
    assert test["ok"] is False and test["code"] == "unreachable"


def test_no_installed_models(client, csrf, fake):
    install_ollama(fake, models=())
    set_settings(client, csrf, {"ollama.url": fake.url, "ollama.model": "tinyllama:latest"})
    status = client.get("/api/llm/status").get_json()
    assert status["models"] == [] and "no models" in status["error"].lower()
    r = client.post("/api/ai/analyze", json={"narrative": NARRATIVE}, headers=csrf)
    assert r.status_code == 400 and r.get_json()["error"]["code"] == "no_models"


def test_model_not_found(fake):
    install_ollama(fake, models=("tinyllama:latest",))
    p = provider(fake.url, model="missing:1b")
    with pytest.raises(LLMError) as exc:
        p.complete([{"role": "user", "content": "hi"}])
    assert exc.value.code == "model_not_found"


def test_inference_timeout(fake):
    install_ollama(fake, delay_s=3)
    p = provider(fake.url, timeout=1)
    started = time.monotonic()
    with pytest.raises(LLMError) as exc:
        p.complete([{"role": "user", "content": "hi"}])
    assert exc.value.code == "timeout"
    assert time.monotonic() - started < 3


def test_streaming_chat_parses_ndjson(fake):
    install_ollama(fake, chat_reply="The data shows three hotspots.")
    chunks = list(provider(fake.url).chat_stream([{"role": "user", "content": "hi"}]))
    assert "".join(chunks) == "The data shows three hotspots."
    sent = [r for r in fake.requests if r["path"] == "/api/chat"][-1]["json"]
    assert sent["stream"] is True and sent["model"] == "tinyllama:latest"


def test_valid_structured_extraction(client, csrf, fake):
    install_ollama(fake, analysis_reply=json.dumps(GOOD))
    set_settings(client, csrf, {"ollama.url": fake.url, "ollama.model": "tinyllama:latest"})
    r = client.post("/api/ai/analyze", json={"narrative": NARRATIVE}, headers=csrf)
    assert r.status_code == 200, r.get_json()
    res = r.get_json()
    assert res["schema"] == "complaint-analysis/1.0"
    f = res["fields"]
    assert f["category"]["value"] == "robbery" and f["category"]["status"] == "extracted"
    assert f["location"]["status"] == "extracted" and f["location"]["evidence"] == "near the Riverside Market gate"
    assert f["date_time"]["status"] == "extracted"
    assert f["priority"]["provisional"] is True and f["priority"]["value"] == "medium"
    assert res["property"][0]["value"] == "15000 rupees"
    assert res["validation"]["attempts"] == 1
    sent = [x for x in fake.requests if x["path"] == "/api/chat"][-1]["json"]
    assert sent["stream"] is False and sent["format"]["type"] == "object"   # JSON schema sent as `format`
    # explicit save as incident
    save = client.post("/api/ai/analysis/save", json={"incident": {"narrative": NARRATIVE, "category": "robbery",
                                                                    "priority": "medium", "location_text": "Riverside Market gate"},
                                                       "analysis": res}, headers=csrf)
    assert save.status_code == 201
    saved = save.get_json()
    assert saved["source"] == "ai_analysis" and saved["analysis"]["reviewed_by_user"] is True
    assert saved["latitude"] is None   # the AI never supplies coordinates
    bad = client.post("/api/ai/analysis/save", json={"incident": {"narrative": NARRATIVE, "category": "theft"},
                                                      "analysis": {"schema": "other"}}, headers=csrf)
    assert bad.status_code == 422


def test_invalid_model_output_triggers_repair_then_error(client, csrf, fake):
    replies = iter(["Sure! Here is what I found: the phone was stolen.", "Still not JSON, sorry."])
    install_ollama(fake, analysis_reply=lambda body: next(replies))
    set_settings(client, csrf, {"ollama.url": fake.url, "ollama.model": "tinyllama:latest"})
    r = client.post("/api/ai/analyze", json={"narrative": NARRATIVE}, headers=csrf)
    assert r.status_code == 422
    err = r.get_json()["error"]
    assert err["code"] == "invalid_output" and "Still not JSON" in err["raw_output"]
    assert len([x for x in fake.requests if x["path"] == "/api/chat"]) == 2   # one repair retry


def test_repair_retry_can_succeed(client, csrf, fake):
    replies = iter(["no json here", "```json\n" + json.dumps(GOOD) + "\n```"])
    install_ollama(fake, analysis_reply=lambda body: next(replies))
    set_settings(client, csrf, {"ollama.url": fake.url, "ollama.model": "tinyllama:latest"})
    res = client.post("/api/ai/analyze", json={"narrative": NARRATIVE}, headers=csrf).get_json()
    assert res["validation"]["attempts"] == 2 and res["validation"]["repaired_json"] is True


def test_json_repair_helpers():
    obj, repaired = extract_json_object('Result: {"summary": "x", "category": "theft",}')
    assert obj["category"] == "theft" and repaired is True
    obj, _ = extract_json_object("{'summary': 'x', 'category': None, 'persons': []}")
    assert obj["category"] is None
    obj, _ = extract_json_object('{"summary": "cut off", "persons": [')
    assert obj["summary"] == "cut off"
    with pytest.raises(AnalysisError) as exc:
        extract_json_object("I'm sorry, I cannot help with that.")
    assert exc.value.code == "refused"
    with pytest.raises(AnalysisError):
        extract_json_object("")


def test_validation_flags_invented_content():
    bad = dict(GOOD)
    bad.update({
        "summary": "Rahul Sharma robbed the complainant under Section 309 IPC, FIR No. 45/2026 at Central Police Station.",
        "location": "12.9716, 77.5946 near Central Police Station",
        "date_time": "2021-07-01 20:30",
        "category": "piracy",
        "priority": "critical",
        "persons": [{"role": "accused Rahul Sharma", "description": "a tall man"}],
        "property": [{"item": "gold watch", "value": "50000"}],
        "extra_field": "should be rejected",
        "evidence": {"summary": "words that are not in the narrative"},
    })
    res = validate_model_output(bad, NARRATIVE)
    f = res["fields"]
    assert "extra_field" in res["validation"]["rejected_fields"]
    types = {x["type"] for x in res["validation"]["removed_content"]}
    assert {"legal section", "FIR / diary number", "police station", "coordinates"} <= types
    assert "309" not in f["summary"]["value"] and "45/2026" not in f["summary"]["value"]
    assert f["summary"]["status"] == "needs_review"
    assert f["category"]["value"] is None and f["category"]["status"] == "unknown"
    assert f["priority"]["value"] is None
    assert f["date_time"]["status"] == "needs_review"
    assert res["persons"][0]["status"] == "needs_review"
    assert "Rahul" not in res["persons"][0]["role"]
    assert res["property"][0]["status"] == "needs_review" and res["property"][0]["value"] is None
    assert "summary" in res["validation"]["fields_needing_review"]


def test_unknown_values_become_unknown_and_missing_info_added():
    obj = {"summary": "A phone was snatched.", "category": "unknown", "location": "", "date_time": "not stated",
           "persons": [], "property": [], "priority": "unknown", "priority_reason": "", "missing_information": [],
           "uncertain_statements": [], "evidence": {}}
    res = validate_model_output(obj, NARRATIVE)
    assert res["fields"]["location"]["status"] == "unknown"
    assert res["fields"]["date_time"]["value"] is None
    assert "Exact location of occurrence" in res["missing_information"]
    with pytest.raises(AnalysisError):
        validate_model_output({"foo": 1}, NARRATIVE)


def test_chat_streams_with_computed_facts(client, csrf, fake):
    install_ollama(fake, chat_reply="H1 has the highest count.")
    set_settings(client, csrf, {"ollama.url": fake.url, "ollama.model": "tinyllama:latest"})
    client.post("/api/demo/load", headers=csrf)
    r = client.post("/api/ai/chat", json={"question": "Which calculated hotspot has the highest incident count?",
                                          "filters": {}, "request_id": "test-req-0001"}, headers=csrf)
    assert r.status_code == 200 and r.mimetype == "application/x-ndjson"
    events = [json.loads(line) for line in r.get_data(as_text=True).splitlines() if line.strip()]
    assert events[0]["type"] == "meta"
    assert events[0]["headline"][0].startswith("Highest-count hotspot: H1 with ")
    assert "".join(e["text"] for e in events if e["type"] == "delta") == "H1 has the highest count."
    assert events[-1]["type"] == "done"
    sent = [x for x in fake.requests if x["path"] == "/api/chat"][-1]["json"]
    system = sent["messages"][0]["content"]
    assert "COMPUTED FACTS" in system and "Calculated hotspots: 5" in system
    assert "Highest-count hotspot" in sent["messages"][-1]["content"]


def test_chat_when_ollama_unavailable_still_returns_facts(client, csrf):
    set_settings(client, csrf, {"ollama.url": "http://127.0.0.1:9", "ollama.model": "tinyllama:latest"})
    client.post("/api/demo/load", headers=csrf)
    r = client.post("/api/ai/chat", json={"question": "Summarize the incidents recorded this week."}, headers=csrf)
    events = [json.loads(line) for line in r.get_data(as_text=True).splitlines() if line.strip()]
    assert events[0]["type"] == "meta" and events[0]["headline"]
    assert events[-1]["type"] == "error" and events[-1]["code"] == "unreachable"
    assert not any(e["type"] == "delta" for e in events)   # no fabricated AI text
    # the rest of the application keeps working
    assert client.get("/api/hotspots").status_code == 200
    assert client.get("/api/analytics/summary").get_json()["kpis"]["total"] > 0
    r = client.post("/api/ai/analyze", json={"narrative": NARRATIVE}, headers=csrf)
    assert r.status_code == 502 and r.get_json()["error"]["code"] == "unreachable"


def test_chat_input_validation(client, csrf):
    assert client.post("/api/ai/chat", json={"question": ""}, headers=csrf).status_code == 422
    assert client.post("/api/ai/chat", json={"question": "x" * 2001}, headers=csrf).status_code == 422
    assert client.post("/api/ai/analyze", json={"narrative": "short"}, headers=csrf).status_code == 422
    assert client.post("/api/ai/cancel", json={"request_id": "../../x"}, headers=csrf).status_code == 400


def test_cancel_registry(app):
    reg = app.extensions["sps"].cancels
    ev = reg.register("abcdefgh")
    assert reg.cancel("abcdefgh") is True and ev.is_set()
    reg.remove("abcdefgh")
    assert reg.cancel("abcdefgh") is False


def test_stream_stops_when_cancelled(fake):
    import threading
    install_ollama(fake, chat_reply=" ".join(["word"] * 200))
    ev = threading.Event()
    p = provider(fake.url)
    got = []
    with pytest.raises(LLMError) as exc:
        for chunk in p.chat_stream([{"role": "user", "content": "hi"}], cancel_event=ev):
            got.append(chunk)
            if len(got) == 3:
                ev.set()
    assert exc.value.code == "cancelled" and len(got) == 3
