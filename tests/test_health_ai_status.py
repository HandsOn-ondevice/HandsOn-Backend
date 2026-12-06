from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.mark.parametrize("agent_enabled", [False, True])
@pytest.mark.parametrize("stt_enabled", [False, True])
def test_health_reports_initialized_ai_adapters_without_network(
    tmp_path, agent_enabled, stt_enabled
):
    token = tmp_path / "test-token.txt"
    token.write_text("test-only-token", encoding="utf-8")
    settings = Settings(
        data_dir=tmp_path / "data",
        heartbeat_timeout=0,
        agent_url="http://127.0.0.1:8767" if agent_enabled else "",
        agent_token_file=str(token),
        stt_url="http://127.0.0.1:8768" if stt_enabled else "",
        stt_token_file=str(token),
    )
    with patch("urllib.request.urlopen", side_effect=AssertionError("health must stay local")):
        with TestClient(create_app(settings)) as client:
            response = client.get("/api/v1/system/health")
    assert response.status_code == 200
    components = response.json()["components"]
    assert components["intent"] == (
        "onDeviceAgent" if agent_enabled else "simulated:simulation-rules-v1"
    )
    assert components["stt"] == ("onDeviceStt" if stt_enabled else "not_connected")
