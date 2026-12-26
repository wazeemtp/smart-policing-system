import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.server import create_app  # noqa: E402
from tests.fakes import FakeLLMServer  # noqa: E402

# Never let a developer's environment leak into tests.
for var in ("SPS_OLLAMA_URL", "SPS_OPENAI_API_KEY", "SPS_ANTHROPIC_API_KEY", "SPS_NVIDIA_API_KEY", "SPS_HOST", "SPS_PORT",
            "SPS_DATA_DIR"):
    os.environ.pop(var, None)


@pytest.fixture
def data_dir(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    return d


@pytest.fixture
def app(data_dir):
    application = create_app({"DATA_DIR": data_dir, "TESTING": True})
    yield application
    application.extensions["sps"].db.close_thread_connection()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def csrf(app):
    return {"X-CSRF-Token": app.config["CSRF_TOKEN"]}


@pytest.fixture
def fake():
    server = FakeLLMServer().start()
    yield server
    server.stop()


@pytest.fixture
def make_incident(client, csrf):
    def _make(**overrides):
        payload = {"narrative": "A fictional bag theft near the market.", "category": "theft", "priority": "medium",
                   "latitude": 12.97, "longitude": 77.59, "location_text": "Market (fictional)"}
        payload.update(overrides)
        resp = client.post("/api/incidents", json=payload, headers=csrf)
        assert resp.status_code == 201, resp.get_json()
        return resp.get_json()
    return _make


def set_settings(client, csrf, changes):
    resp = client.put("/api/settings", json=changes, headers=csrf)
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()
