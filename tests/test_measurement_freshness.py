import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models import ExecutionPolicy
from app.storage import Database
from tests.conftest import OP, Flow


@pytest.mark.parametrize(
    "version,delay,status",
    [
        ("1.1.0", 6, 200),
        ("1.1.0", 29, 200),
        ("1.1.0", 31, 423),
        ("1.0.0", 6, 423),
    ],
)
def test_confirmation_uses_approved_version_window(client, clock, version, delay, status):
    flow = Flow(client, procedure_version=version)
    flow.start()
    flow.sample()
    clock.offset += delay
    response = flow.complete(expected=status)
    if status == 423:
        assert response.json()["error"]["code"] == "SENSOR_STALE"
        assert flow.get()["phase"] == "held"
    else:
        assert flow.get()["execution"]["attempts"][-1]["status"] == "valid"


def test_new_defaults_and_explicit_legacy_version_are_distinct(client):
    latest = client.get("/api/v1/procedures/kit-distance", headers=OP).json()
    legacy = client.get("/api/v1/procedures/kit-distance?version=1.0.0", headers=OP).json()
    assert latest["version"] == "1.1.0"
    assert latest["execution"]["staleAfterMs"] == 30000
    assert legacy["execution"]["staleAfterMs"] == 5000
    assert (
        client.get("/api/v1/work-profiles", headers=OP).json()[0]["policy"]["staleAfterMs"] == 30000
    )
    assert Flow(client).get()["procedure"]["version"] == "1.1.0"
    assert ExecutionPolicy.model_fields["staleAfterMs"].default == 30000


def test_restart_adds_new_version_without_rewriting_legacy_session(settings):
    with TestClient(create_app(settings)) as client:
        storage = client.app.state.service.db
        with storage.transaction() as db:
            existing = storage.get(db, "procedure", "kit-distance@1.0.0")
            existing["execution"]["distanceMaxCm"] = 40.0
            existing["title"] = "기존에 조정한 절차"
            storage.put(db, "procedure", "kit-distance@1.0.0", existing)
        flow = Flow(client, procedure_version="1.0.0")
        legacy = client.get("/api/v1/procedures/kit-distance?version=1.0.0", headers=OP).json()
        snapshot = flow.get()["procedure"]
    storage = Database(settings.data_dir / "handson.db")
    with storage.transaction() as db:
        db.execute(
            "DELETE FROM documents WHERE kind=? AND id=?", ("procedure", "kit-distance@1.1.0")
        )
    with TestClient(create_app(settings)) as client:
        assert (
            client.get("/api/v1/procedures/kit-distance?version=1.0.0", headers=OP).json() == legacy
        )
        assert client.get(f"/api/v1/sessions/{flow.id}", headers=OP).json()["procedure"] == snapshot
        new = client.get("/api/v1/procedures/kit-distance?version=1.1.0", headers=OP).json()
        assert new["execution"]["staleAfterMs"] == 30000
        assert new["execution"]["distanceMaxCm"] == 40.0
        assert new["title"] == legacy["title"]
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/procedures/kit-distance?version=1.1.0", headers=OP).json() == new
