import pytest

from app.config import DEFAULT_CORS_ORIGINS, Settings
from tests.conftest import OP


@pytest.mark.parametrize("private_network", [False, True])
@pytest.mark.parametrize("origin", DEFAULT_CORS_ORIGINS)
def test_local_web_preflight_supports_board_network(client, private_network, origin):
    headers = {
        "Origin": origin,
        "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "authorization,content-type",
    }
    if private_network:
        headers["Access-Control-Request-Private-Network"] = "true"
    response = client.options("/api/v1/work-profiles", headers=headers)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    if private_network:
        assert response.headers["access-control-allow-private-network"] == "true"


def test_private_network_does_not_allow_unknown_web_origin(client):
    response = client.options(
        "/api/v1/work-profiles",
        headers={
            "Origin": "http://not-in-allowlist.example",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
            "Access-Control-Request-Private-Network": "true",
        },
    )
    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_cors_does_not_replace_bearer_authentication(client):
    origin = {"Origin": "http://localhost:8081"}
    assert client.get("/api/v1/work-profiles", headers=origin).status_code == 401
    assert (
        client.get(
            "/api/v1/work-profiles",
            headers={
                **origin,
                "Authorization": "Bearer wrong",
            },
        ).status_code
        == 401
    )
    assert client.get("/api/v1/work-profiles", headers={**origin, **OP}).status_code == 200


def test_environment_can_override_origins_and_default_matches_settings(monkeypatch):
    monkeypatch.delenv("HANDSON_CORS_ORIGINS", raising=False)
    assert Settings.from_env().cors_origins == Settings().cors_origins == DEFAULT_CORS_ORIGINS
    monkeypatch.setenv("HANDSON_CORS_ORIGINS", "http://localhost:8094,http://localhost:9325")
    assert Settings.from_env().cors_origins == ("http://localhost:8094", "http://localhost:9325")
