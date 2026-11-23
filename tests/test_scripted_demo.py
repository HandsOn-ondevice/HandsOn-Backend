from dataclasses import replace
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import create_app
from app.scripted_demo import MATERIALS, TITLE, TRANSCRIPT
from tests.conftest import EX, OP, Flow
from tests.test_api import wav


def test_scripted_expert_to_student_result(settings):
    demo = replace(settings, demo_scenario="sensor-node-v1")
    with TestClient(create_app(demo)) as client:
        upload = client.post(
            "/api/v1/recordings",
            headers={**EX, "Idempotency-Key": "record-demo"},
            files={"file": ("demo.wav", wav(), "audio/wav")},
        ).json()
        transcript = client.post(
            "/api/v1/transcriptions",
            headers=EX,
            json={"requestId": "stt-demo", "recordingId": upload["id"]},
        ).json()
        assert transcript["text"] == TRANSCRIPT and transcript["dataOrigin"] == "simulation"
        draft = client.post(
            "/api/v1/procedures/drafts",
            headers=EX,
            json={"requestId": "draft-demo", "title": "시연", "confirmedText": transcript["text"]},
        ).json()
        assert (
            len(draft["steps"]) == 5 and draft["materials"] == MATERIALS and draft["title"] == TITLE
        )
        assert draft["execution"]["conditions"][0]["repetitions"] == 1
        draft = client.patch(
            f"/api/v1/procedures/{draft['id']}/draft",
            headers=EX,
            json={
                "requestId": "review-demo",
                "expectedRevision": 0,
                "steps": [{**s, "needsReview": False} for s in draft["steps"]],
                "pendingItems": [],
                "execution": draft["execution"],
            },
        ).json()
        approved = client.post(
            f"/api/v1/procedures/{draft['id']}/approve",
            headers=EX,
            json={
                "requestId": "approve-demo",
                "expectedRevision": draft["revision"],
                "reason": "시연 기준 검토",
            },
        ).json()
        created = client.post(
            "/api/v1/sessions",
            headers=OP,
            json={
                "requestId": "session-demo",
                "procedureId": approved["procedureId"],
                "procedureVersion": approved["version"],
            },
        ).json()
        flow = object.__new__(Flow)
        flow.client = client
        flow.id = created["sessionId"]
        flow.prepare()
        flow.command("startDeviceCheck")
        flow.wait()
        voice = client.post(
            f"/api/v1/sessions/{flow.id}/voice/audio",
            headers=OP,
            files={"file": ("start.wav", wav(), "audio/wav")},
        ).json()
        assert (
            voice["command"] == {"type": "startExecution"}
            and voice["transcript"]["dataOrigin"] == "simulation"
        )
        assert flow.get()["phase"] == "readyToExecute"
        flow.command("startExecution")
        sample = flow.sample()
        readings = sample["report"]["diagnostics"]["sensors"]
        assert readings[0]["readings"][0]["value"] == 16.7
        assert readings[1]["readings"][0]["value"] == 2135
        flow.complete()
        assert flow.get()["phase"] == "completed" and flow.get()["actuator"]["state"] == "off"
        assert any(
            r["id"] == flow.id
            for r in client.get("/api/v1/home/expert", headers=EX).json()["results"]
        )
    assert (settings.data_dir / "scripted-demo" / "handson.db").is_file()
    assert not (settings.data_dir / "handson.db").exists()


def test_demo_can_control_real_led_without_claiming_real_sensor_data(settings):
    calls = []

    def led(self, state, config):
        calls.append(state)
        return {"success": True, "state": "on" if state else "off", "dataOrigin": "hardware"}

    with patch("app.adapters.HardwareDevice.set_led", led):
        with TestClient(
            create_app(replace(settings, mode="hardware", demo_scenario="sensor-node-v1"))
        ) as client:
            health = client.get("/api/v1/system/health").json()
            assert (
                health["dataOrigin"] == "simulation" and health["demoScenario"] == "sensor-node-v1"
            )
            report = client.get("/api/v1/sensors/latest", headers=OP).json()
            assert report["dataOrigin"] == "simulation"
    assert calls and all(state is False for state in calls)
