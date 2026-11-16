import io
import wave

import pytest

from app.catalog import POLICY
from app.config import Settings
from tests.conftest import EX, OP


def test_catalog_health_and_auth(client):
    health = client.get("/api/v1/system/health").json()
    assert health["executionMode"] == "simulation"
    assert health["hardwareVerified"] is False and health["maumConnected"] is False
    assert client.get("/api/v1/procedures").status_code == 401
    assert (
        client.get("/api/v1/procedures", headers={"Authorization": "Bearer wrong"}).status_code
        == 401
    )
    assert client.get("/api/v1/simulation", headers=OP).status_code == 403
    assert client.post("/api/v1/sessions", headers=EX, json={"requestId": "x"}).status_code == 403
    assert client.get("/api/v1/environments", headers=OP).json()[0]["id"] == "kit-lab"
    assert client.get("/api/v1/procedures/kit-distance", headers=OP).json()["version"] == "1.0.0"
    assert client.get("/api/v1/procedures?environmentId=unknown", headers=OP).status_code == 404
    assert (
        client.get("/api/v1/work-profiles", headers=OP)
        .json()[0]["policyStatus"]
        .startswith("simulation")
    )
    assert client.get("/api/v1/devices", headers=OP).json()["hardwareModel"] is None
    assert client.get("/api/v1/home/expert", headers=EX).status_code == 200
    assert client.post("/api/v1/speech", headers=OP).json()["error"]["code"] == "TTS_NOT_CONNECTED"


@pytest.mark.parametrize(
    "payload",
    [
        {"requestId": "x", "procedure": {"approval": "approved"}},
        {"requestId": "../x"},
        {"requestId": "x", "operatorId": "someone-else"},
    ],
)
def test_cannot_supply_client_approved_snapshot(client, payload):
    assert client.post("/api/v1/sessions", headers=OP, json=payload).status_code == 422


@pytest.mark.parametrize(
    "command",
    [
        {"type": "setPreparationCheck", "checkId": "materials", "checked": "true"},
        {"type": "setPreparationCheck", "checkId": "materials", "checked": True, "execute": "rm"},
        {"type": "setGPIO", "pin": 17},
    ],
)
def test_strict_commands(flow, client, command):
    r = client.post(
        f"/api/v1/sessions/{flow.id}/commands",
        headers=OP,
        json={"requestId": "bad", "expectedRevision": 0, "command": command},
    )
    assert r.status_code == 422
    assert flow.get()["revision"] == 0


def test_idempotency_header_must_match(client):
    r = client.post(
        "/api/v1/sessions",
        headers={**OP, "Idempotency-Key": "different"},
        json={"requestId": "original"},
    )
    assert r.status_code == 409


def test_procedure_review_required_and_versions_immutable(client):
    draft = client.post(
        "/api/v1/procedures/drafts",
        headers=EX,
        json={
            "requestId": "draft-1",
            "title": "새 거리 절차",
            "confirmedText": "센서를 확인하고 3회 측정하세요.",
        },
    ).json()
    identifier = draft["id"]
    approve_url = f"/api/v1/procedures/{identifier}/approve"
    blocked = client.post(
        approve_url,
        headers=EX,
        json={"requestId": "approve-early", "expectedRevision": 0, "reason": "검토"},
    )
    assert blocked.status_code == 422
    patch = {
        "requestId": "patch-1",
        "expectedRevision": 0,
        "steps": [
            {
                "id": "measure",
                "title": "측정",
                "description": "거리를 확인하세요.",
                "needsReview": False,
            }
        ],
        "pendingItems": [],
        "execution": POLICY,
    }
    updated = client.patch(f"/api/v1/procedures/{identifier}/draft", headers=EX, json=patch)
    assert updated.status_code == 200, updated.text
    p1 = client.post(
        approve_url,
        headers=EX,
        json={"requestId": "approve-1", "expectedRevision": 1, "reason": "기준 확인"},
    ).json()
    assert p1["version"] == "1.0.0"
    created = client.post(
        "/api/v1/sessions",
        headers=OP,
        json={"requestId": "use-v1", "procedureId": identifier, "procedureVersion": "1.0.0"},
    )
    assert created.status_code == 201, created.text
    patch.update(requestId="patch-2", expectedRevision=1)
    patch["execution"] = {**POLICY, "distanceMaxCm": 24.0}
    assert (
        client.patch(f"/api/v1/procedures/{identifier}/draft", headers=EX, json=patch).status_code
        == 200
    )
    p2 = client.post(
        approve_url,
        headers=EX,
        json={"requestId": "approve-2", "expectedRevision": 2, "reason": "기준 변경"},
    ).json()
    assert p2["version"] == "2.0.0"
    current = client.get(f"/api/v1/sessions/{created.json()['sessionId']}", headers=OP).json()
    assert current["procedure"]["execution"]["distanceMaxCm"] == 25.0
    assert client.get(f"/api/v1/procedures/{identifier}?version=1.0.0", headers=OP).json() == p1


def test_invalid_approval_policy_rejected(client):
    draft = client.post(
        "/api/v1/procedures/drafts",
        headers=EX,
        json={"requestId": "d", "title": "제목", "confirmedText": "설명"},
    ).json()
    invalid = {**POLICY, "distanceMinCm": 30.0, "distanceMaxCm": 10.0}
    patch = {
        "requestId": "p",
        "expectedRevision": 0,
        "steps": draft["steps"],
        "pendingItems": [],
        "execution": invalid,
    }
    assert (
        client.patch(f"/api/v1/procedures/{draft['id']}/draft", headers=EX, json=patch).status_code
        == 422
    )


def wav():
    out = io.BytesIO()
    with wave.open(out, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(16000)
        writer.writeframes(b"\x00\x00" * 160)
    return out.getvalue()


def test_recording_idempotency_and_explicit_mock_stt(client):
    data = wav()
    headers = {**EX, "Idempotency-Key": "audio-1"}
    recording = client.post(
        "/api/v1/recordings",
        headers=headers,
        files={"file": ("../../escape.wav", data, "audio/wav")},
    )
    assert recording.status_code == 201, recording.text
    r = recording.json()
    replay = client.post(
        "/api/v1/recordings", headers=headers, files={"file": ("ignored.wav", data, "audio/wav")}
    )
    assert replay.json() == r
    assert client.get(f"/api/v1/recordings/{r['id']}/audio", headers=EX).content == data
    assert client.get(f"/api/v1/recordings/{r['id']}", headers=OP).status_code == 403
    missing = client.post(
        "/api/v1/transcriptions", headers=EX, json={"requestId": "no-stt", "recordingId": r["id"]}
    )
    assert missing.status_code == 503
    fixture = client.post(
        "/api/v1/simulation/transcripts",
        headers=EX,
        json={"requestId": "fixture", "recordingId": r["id"], "text": "모의 인식 텍스트"},
    )
    assert fixture.status_code == 200
    transcript = client.post(
        "/api/v1/transcriptions", headers=EX, json={"requestId": "mock-stt", "recordingId": r["id"]}
    ).json()
    assert transcript["text"] == "모의 인식 텍스트"
    assert transcript["dataOrigin"] == "simulation"
    assert client.get(f"/api/v1/transcriptions/{transcript['id']}", headers=EX).json() == transcript


def test_empty_wrong_type_and_oversize_recordings(client, monkeypatch):
    assert (
        client.post(
            "/api/v1/recordings",
            headers={**EX, "Idempotency-Key": "empty"},
            files={"file": ("x.wav", b"", "audio/wav")},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/v1/recordings",
            headers={**EX, "Idempotency-Key": "wrong"},
            files={"file": ("x.wav", b"not-wav", "audio/wav")},
        ).status_code
        == 415
    )
    object.__setattr__(client.app.state.service.settings, "max_upload_bytes", 10)
    assert (
        client.post(
            "/api/v1/recordings",
            headers={**EX, "Idempotency-Key": "large"},
            files={"file": ("x.wav", wav(), "audio/wav")},
        ).status_code
        == 413
    )


def test_websocket_auth_and_durable_event_replay(flow, client):
    flow.command("setPreparationCheck", checkId="materials", checked=True)
    s = flow.get()
    with client.websocket_connect(f"/ws/v1/sessions/{flow.id}") as ws:
        ws.send_json({"token": "demo-operator-token", "lastEventSequence": 1})
        events = []
        while True:
            item = ws.receive_json()
            if item.get("eventType") == "session.state":
                assert item["session"]["revision"] == s["revision"]
                break
            events.append(item)
        assert [x["eventSequence"] for x in events] == list(range(2, len(s["events"]) + 1))
        ws.send_json({"type": "heartbeat"})
        assert ws.receive_json()["eventType"] == "heartbeat.ack"
    with client.websocket_connect(f"/ws/v1/sessions/{flow.id}") as ws:
        ws.send_json({"token": "wrong"})
        assert ws.receive_json()["error"]["code"] == "UNAUTHORIZED"


def test_exports_history_and_expert_review(flow, client):
    flow.start()
    for _ in range(3):
        flow.sample()
        flow.complete()
    export = client.get(f"/api/v1/sessions/{flow.id}/export?format=csv", headers=OP)
    assert "simulation" in export.text and "confirmedAt" in export.text
    assert len(export.text.splitlines()) == 4
    assert (
        client.get(f"/api/v1/sessions/{flow.id}/export?format=json", headers=OP).json()["phase"]
        == "completed"
    )
    history = client.get(f"/api/v1/sessions/{flow.id}/history?after=1&limit=2", headers=OP).json()
    assert len(history["events"]) == 2 and history["hasMore"]
    r = client.post(
        f"/api/v1/results/{flow.id}/reviews",
        headers=EX,
        json={"requestId": "review", "decision": "remeasureRequested", "comment": "다시 확인"},
    )
    assert r.status_code == 200
    assert flow.get()["phase"] == "completed"  # Review never silently reopens an immutable result.


def test_hardware_mode_fails_closed(tmp_path):
    with pytest.raises(ValueError, match="simulation"):
        Settings(data_dir=tmp_path, mode="hardware")


def test_backup_includes_committed_session(client, flow, tmp_path):
    import sqlite3

    from scripts.backup import backup

    flow.command("setPreparationCheck", checkId="materials", checked=True)
    destination = tmp_path / "snapshot.db"
    backup(tmp_path / "handson.db", destination)
    with sqlite3.connect(destination) as db:
        data = db.execute(
            "SELECT data FROM documents WHERE kind='session' AND id=?", (flow.id,)
        ).fetchone()
        assert data and '"materials"' in data[0]
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    with pytest.raises(ValueError, match="exists"):
        backup(tmp_path / "handson.db", destination)


def test_total_http_body_limit_and_output_schema(client):
    response = client.post(
        "/api/v1/sessions", headers={**OP, "Content-Length": "999999999"}, content=b"{}"
    )
    assert response.status_code == 413
    schema = client.get("/openapi.json").json()
    assert "Session" in schema["components"]["schemas"]
    assert "dataOrigin" in schema["components"]["schemas"]["Session"]["properties"]
