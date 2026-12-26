"""Cloud providers (OpenAI-compatible, Anthropic, NVIDIA) against mocked endpoints. No real keys are used."""
import json
import logging
import time

import pytest

from app.llm.anthropic import AnthropicProvider
from app.llm.base import LLMError, ProviderConfig, redact
from app.llm.openai_compat import OpenAICompatibleProvider
from app.settings_store import mask_secret
from tests.conftest import set_settings

KEY = "sk-test-0123456789abcdefSECRET"


def openai_routes(fake, reply="Computed facts explained.", models=("gpt-test",)):
    fake.json_route("GET", "/v1/models", {"object": "list", "data": [{"id": m, "object": "model"} for m in models]})

    def chat(req):
        if req["headers"].get("Authorization") != f"Bearer {KEY}":
            return 401, {}, {"error": {"message": f"Incorrect API key provided: {req['headers'].get('Authorization', '')[7:]}", "type": "invalid_request_error"}}
        body = req["json"]
        if body.get("stream"):
            def gen():
                for w in reply.split(" "):
                    yield "data: " + json.dumps({"choices": [{"delta": {"content": w + " "}}]}) + "\n\n"
                yield "data: [DONE]\n\n"
            return 200, {"Content-Type": "text/event-stream"}, gen()
        return 200, {}, {"choices": [{"message": {"role": "assistant", "content": reply}}]}
    fake.route("POST", "/v1/chat/completions", chat)


def anthropic_routes(fake, reply="Explained by Claude."):
    fake.json_route("GET", "/v1/models", {"data": [{"id": "claude-test", "display_name": "Claude Test", "type": "model"}]})

    def messages(req):
        h = req["headers"]
        if h.get("x-api-key") != KEY:
            return 401, {}, {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}
        assert h.get("anthropic-version") == "2023-06-01"
        body = req["json"]
        if body.get("stream"):
            def gen():
                yield "event: message_start\ndata: " + json.dumps({"type": "message_start", "message": {}}) + "\n\n"
                for w in reply.split(" "):
                    yield "event: content_block_delta\ndata: " + json.dumps({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": w + " "}}) + "\n\n"
                yield "event: message_stop\ndata: " + json.dumps({"type": "message_stop"}) + "\n\n"
            return 200, {"Content-Type": "text/event-stream"}, gen()
        return 200, {}, {"content": [{"type": "text", "text": reply}], "stop_reason": "end_turn"}
    fake.route("POST", "/v1/messages", messages)


def oa(url, key=KEY, model="gpt-test", flavor="openai", timeout=5):
    return OpenAICompatibleProvider(ProviderConfig(provider=flavor, base_url=url + "/v1", model=model, api_key=key,
                                                   timeout_s=timeout), flavor=flavor)


def an(url, key=KEY, model="claude-test", timeout=5):
    return AnthropicProvider(ProviderConfig(provider="anthropic", base_url=url, model=model, api_key=key, timeout_s=timeout))


def test_provider_configuration_validation(client, csrf):
    assert client.put("/api/settings", json={"llm.provider": "skynet"}, headers=csrf).status_code == 422
    assert client.put("/api/settings", json={"openai.base_url": "not a url"}, headers=csrf).status_code == 422
    assert client.put("/api/settings", json={"anthropic.base_url": "https://user:pw@api.example.com"}, headers=csrf).status_code == 422
    assert client.put("/api/settings", json={"nvidia.model": "bad model name!"}, headers=csrf).status_code == 422
    assert client.post("/api/settings/secret", json={"provider": "ollama", "api_key": "x"}, headers=csrf).status_code == 422
    assert client.post("/api/settings/secret", json={"provider": "openai", "api_key": "has space"}, headers=csrf).status_code == 422
    ok = set_settings(client, csrf, {"nvidia.model": "meta/llama-3.3-70b-instruct"})
    assert ok["settings"]["nvidia.base_url"] == "https://integrate.api.nvidia.com/v1"
    assert ok["settings"]["anthropic.base_url"] == "https://api.anthropic.com"
    assert ok["settings"]["llm.provider"] == "ollama"   # never switched implicitly


def test_missing_api_key(fake):
    openai_routes(fake)
    with pytest.raises(LLMError) as exc:
        oa(fake.url, key="").complete([{"role": "user", "content": "hi"}])
    assert exc.value.code == "missing_api_key"
    with pytest.raises(LLMError) as exc:
        an(fake.url, key="").list_models()
    assert exc.value.code == "missing_api_key"


def test_invalid_key_is_auth_failure_and_not_echoed(fake):
    openai_routes(fake)
    wrong = "sk-wrong-key-abcdef123456"
    with pytest.raises(LLMError) as exc:
        oa(fake.url, key=wrong).complete([{"role": "user", "content": "hi"}])
    assert exc.value.code == "auth_failed"
    assert wrong not in exc.value.message and "[REDACTED]" in exc.value.message
    anthropic_routes(fake)
    with pytest.raises(LLMError) as exc:
        an(fake.url, key="sk-ant-wrongkey123456").complete([{"role": "user", "content": "hi"}])
    assert exc.value.code == "auth_failed"


def test_timeout_and_network_errors(fake):
    fake.route("POST", "/v1/chat/completions", lambda req: (time.sleep(2.5), (200, {}, {}))[1])
    with pytest.raises(LLMError) as exc:
        oa(fake.url, timeout=1).complete([{"role": "user", "content": "hi"}])
    assert exc.value.code == "timeout"
    with pytest.raises(LLMError) as exc:
        oa("http://127.0.0.1:9").complete([{"role": "user", "content": "hi"}])
    assert exc.value.code == "unreachable"
    with pytest.raises(LLMError) as exc:
        an("http://127.0.0.1:9").list_models()
    assert exc.value.code == "unreachable"


def test_malformed_responses(fake):
    fake.route("POST", "/v1/chat/completions", lambda req: (200, {"Content-Type": "application/json"}, b"<html>oops</html>"))
    with pytest.raises(LLMError) as exc:
        oa(fake.url).complete([{"role": "user", "content": "hi"}])
    assert exc.value.code == "malformed_response"
    fake.json_route("POST", "/v1/chat/completions", {"choices": []})
    with pytest.raises(LLMError) as exc:
        oa(fake.url).complete([{"role": "user", "content": "hi"}])
    assert exc.value.code == "malformed_response"
    fake.json_route("POST", "/v1/messages", {"unexpected": True})
    with pytest.raises(LLMError) as exc:
        an(fake.url).complete([{"role": "user", "content": "hi"}])
    assert exc.value.code == "malformed_response"
    fake.json_route("GET", "/v1/models", {"nope": 1})
    with pytest.raises(LLMError):
        oa(fake.url).list_models()
    fake.route("POST", "/v1/chat/completions", lambda req: (200, {"Content-Type": "text/event-stream"}, iter(["data: {broken\n\n"])))
    with pytest.raises(LLMError) as exc:
        list(oa(fake.url).chat_stream([{"role": "user", "content": "hi"}]))
    assert exc.value.code == "malformed_response"
    fake.json_route("POST", "/v1/chat/completions", {"error": {"message": "rate limited"}}, status=429)
    with pytest.raises(LLMError) as exc:
        oa(fake.url).complete([{"role": "user", "content": "hi"}])
    assert exc.value.code == "rate_limited"


def test_openai_and_nvidia_request_format(fake):
    openai_routes(fake)
    assert "".join(oa(fake.url).chat_stream([{"role": "user", "content": "hi"}])).strip() == "Computed facts explained."
    assert oa(fake.url).complete([{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}]) == "Computed facts explained."
    req = [r for r in fake.requests if r["path"] == "/v1/chat/completions"][-1]
    assert req["headers"]["Authorization"] == f"Bearer {KEY}"
    assert req["json"]["model"] == "gpt-test" and req["json"]["messages"][0]["role"] == "system"
    assert "max_tokens" in req["json"]       # non-OpenAI host (NVIDIA / compatible) uses max_tokens
    assert oa(fake.url, flavor="nvidia").list_models() == [{"name": "gpt-test"}]


def test_anthropic_request_format_and_streaming(fake):
    anthropic_routes(fake)
    text = "".join(an(fake.url).chat_stream([{"role": "system", "content": "SYS"}, {"role": "user", "content": "hi"}]))
    assert text.strip() == "Explained by Claude."
    req = [r for r in fake.requests if r["path"] == "/v1/messages"][-1]
    assert req["json"]["system"] == "SYS"
    assert req["json"]["messages"] == [{"role": "user", "content": "hi"}]
    assert "max_tokens" in req["json"] and "temperature" not in req["json"]
    assert req["headers"]["x-api-key"] == KEY and req["headers"]["anthropic-version"] == "2023-06-01"
    assert an(fake.url).list_models()[0]["name"] == "claude-test"


def test_secret_masking_and_storage(client, csrf, app, data_dir):
    r = client.post("/api/settings/secret", json={"provider": "anthropic", "api_key": KEY}, headers=csrf)
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert KEY not in body
    st = r.get_json()["secrets"]["anthropic"]
    assert st["configured"] is True and st["masked"] == mask_secret(KEY) and st["masked"].endswith(KEY[-4:])
    settings_body = client.get("/api/settings").get_data(as_text=True)
    assert KEY not in settings_body
    assert KEY not in client.get("/api/health").get_data(as_text=True)
    assert KEY not in client.get("/api/meta").get_data(as_text=True)
    secrets_file = data_dir / "secrets.json"
    assert secrets_file.exists()
    import os
    import stat
    if os.name == "posix":
        assert stat.S_IMODE(secrets_file.stat().st_mode) == 0o600
    r = client.delete("/api/settings/secret/anthropic", headers=csrf)
    assert r.get_json()["secrets"]["anthropic"]["configured"] is False
    assert not secrets_file.exists()


def test_environment_key_overrides_and_is_reported(client, monkeypatch):
    monkeypatch.setenv("SPS_NVIDIA_API_KEY", "nvapi-env-key-1234567890")
    st = client.get("/api/settings").get_json()["secrets"]["nvidia"]
    assert st["source"] == "environment" and st["configured"] is True
    assert "nvapi-env-key-1234567890" not in client.get("/api/settings").get_data(as_text=True)


def test_no_credential_leakage_into_logs(client, csrf, fake, app, caplog):
    openai_routes(fake)
    client.post("/api/settings/secret", json={"provider": "openai", "api_key": KEY}, headers=csrf)
    set_settings(client, csrf, {"openai.base_url": fake.url + "/v1", "openai.model": "gpt-test"})
    logger = logging.getLogger("sps")
    logger.propagate = True
    try:
        with caplog.at_level(logging.INFO, logger="sps"):
            client.post("/api/llm/test", json={"provider": "openai"}, headers=csrf)
            logging.getLogger("sps.test").warning("diagnostic with key %s and Bearer %s", KEY, KEY)
    finally:
        logger.propagate = False
    text = caplog.text
    assert KEY not in text
    assert "[REDACTED]" in text
    assert redact(f"Authorization: Bearer {KEY}") == "Authorization: Bearer [REDACTED]"
    assert "nvapi-" not in redact("key nvapi-abcdefghijklmnop")


def test_cloud_requires_explicit_consent_and_no_silent_switch(client, csrf, fake):
    openai_routes(fake, reply="Cloud answer.")
    client.post("/api/settings/secret", json={"provider": "openai", "api_key": KEY}, headers=csrf)
    set_settings(client, csrf, {"openai.base_url": fake.url + "/v1", "openai.model": "gpt-test", "llm.provider": "openai"})
    client.post("/api/demo/load", headers=csrf)
    r = client.post("/api/ai/chat", json={"question": "Summarize the incidents recorded this week."}, headers=csrf)
    assert r.status_code == 409
    err = r.get_json()["error"]
    assert err["code"] == "consent_required" and err["destination"]["host"].startswith("127.0.0.1")
    assert not [x for x in fake.requests if x["path"] == "/v1/chat/completions"]   # nothing was sent
    r = client.post("/api/ai/analyze", json={"narrative": "A fictional complaint narrative about a stolen bicycle."}, headers=csrf)
    assert r.status_code == 409
    r = client.post("/api/ai/chat", json={"question": "Summarize the incidents recorded this week.", "cloud_consent": True}, headers=csrf)
    events = [json.loads(x) for x in r.get_data(as_text=True).splitlines() if x.strip()]
    assert events[0]["kind"] == "cloud" and events[0]["narratives_shared"] is False
    assert "".join(e.get("text", "") for e in events).strip() == "Cloud answer."
    sent = [x for x in fake.requests if x["path"] == "/v1/chat/completions"][-1]["json"]
    system = sent["messages"][0]["content"]
    assert "Fictional" not in system or "complainant" not in system.lower()   # narratives withheld by default
    status = client.get("/api/llm/status").get_json()
    assert status["kind"] == "cloud" and status["provider"] == "openai"


def test_failed_cloud_does_not_break_local(client, csrf, fake):
    from tests.fakes import install_ollama
    install_ollama(fake, chat_reply="Local answer.")
    set_settings(client, csrf, {"ollama.url": fake.url, "ollama.model": "tinyllama:latest",
                                "anthropic.base_url": "http://127.0.0.1:9", "anthropic.model": "claude-test"})
    client.post("/api/settings/secret", json={"provider": "anthropic", "api_key": KEY}, headers=csrf)
    t = client.post("/api/llm/test", json={"provider": "anthropic"}, headers=csrf).get_json()
    assert t["ok"] is False
    assert client.get("/api/llm/status").get_json()["provider"] == "ollama"
    r = client.post("/api/ai/chat", json={"question": "Explain the limitations of this heatmap."}, headers=csrf)
    events = [json.loads(x) for x in r.get_data(as_text=True).splitlines() if x.strip()]
    assert "".join(e.get("text", "") for e in events) == "Local answer."
