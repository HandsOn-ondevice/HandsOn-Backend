import csv
import io
from dataclasses import replace
from subprocess import CompletedProcess
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.adapters import Clock, HardwareDevice, SimulatedDevice
from app.main import create_app
from tests.conftest import EX, OP, Flow


class FakeHardware(SimulatedDevice):
    """검증용 장치. 실제 GPIO를 호출하거나 실물 검증을 대신하지 않습니다."""

    origin = "hardware"
    fail_light = False

    def read(self, config, clock, sequence):
        report = super().read(config, clock, sequence)
        if self.fail_light:
            report["sensors"][1].update(status="error", readings=[])
        return report


def test_hardware_health_reports_last_check_without_claiming_physical_verification(settings):
    device = FakeHardware()
    with TestClient(create_app(replace(settings, mode="hardware"), device=device)) as client:
        health = client.get("/api/v1/system/health").json()
        assert health["executionMode"] == health["dataOrigin"] == "hardware"
        assert health["components"]["sensor"] == "hardware:not_checked"
        assert health["lastSensorCheckAt"] is None
        client.get("/api/v1/sensors/latest", headers=OP).raise_for_status()
        health = client.get("/api/v1/system/health").json()
        assert health["components"]["sensor"] == "hardware:ready"
        assert health["lastSensorCheckAt"]
        assert health["hardwareVerified"] is False
        assert health["maumConnected"] is False
        device.fail_light = True
        client.get("/api/v1/sensors/latest", headers=OP).raise_for_status()
        assert (
            client.get("/api/v1/system/health").json()["components"]["sensor"] == "hardware:error"
        )


def test_hardware_session_origins_and_led_commands_survive_result_export(settings):
    with TestClient(
        create_app(replace(settings, mode="hardware"), device=FakeHardware())
    ) as client:
        flow = Flow(client)
        flow.start()
        assert flow.get()["actuator"] == {"success": True, "state": "on", "dataOrigin": "hardware"}
        flow.command("pause")
        assert flow.get()["actuator"]["state"] == "off"
        flow.command("resume")
        for _ in range(3):
            attempt = flow.sample()
            assert attempt["report"]["dataOrigin"] == "hardware"
            flow.complete()
        session = flow.get()
        assert session["phase"] == "completed"
        assert session["actuator"]["state"] == "off"
        assert session["executionMode"] == session["dataOrigin"] == "hardware"
        assert all(e["dataOrigin"] == "hardware" for e in session["events"])
        assert all(e["dataOrigin"] == "hardware" for e in session["evidence"])
        result = client.get(f"/api/v1/results/{flow.id}", headers=OP).json()
        assert result["dataOrigin"] == "hardware"
        exported = client.get(f"/api/v1/sessions/{flow.id}/export?format=csv", headers=OP)
        rows = list(csv.DictReader(io.StringIO(exported.text.lstrip("\ufeff"))))
        assert rows and {r["dataOrigin"] for r in rows} == {"hardware"}
        home = client.get("/api/v1/home/expert", headers=EX).json()
        assert home["dataOrigin"] == home["results"][0]["dataOrigin"] == "hardware"
        for path in ("/devices", "/environments", "/work-profiles"):
            data = client.get("/api/v1" + path, headers=OP).json()
            assert (data[0] if isinstance(data, list) else data)["dataOrigin"] == "hardware"
    with TestClient(create_app(settings)) as client:
        result = client.get(f"/api/v1/results/{flow.id}", headers=OP).json()
        assert result["dataOrigin"] == "hardware"
        assert result["session"]["executionMode"] == "hardware"
        home = client.get("/api/v1/home/expert", headers=EX).json()
        assert home["dataOrigin"] == "simulation"
        assert home["results"][0]["dataOrigin"] == "hardware"


def test_hardware_disables_fault_injection_and_preserves_mock_ai_origin(settings):
    with TestClient(
        create_app(replace(settings, mode="hardware"), device=FakeHardware())
    ) as client:
        assert client.get("/api/v1/simulation", headers=EX).json()["enabled"] is False
        response = client.post(
            "/api/v1/simulation",
            headers=EX,
            json={
                "requestId": "hardware-no-fixture",
                "config": {"scenario": "timeout"},
            },
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "SIMULATION_DISABLED"
        flow = Flow(client)
        voice = client.post(
            f"/api/v1/sessions/{flow.id}/voice/interpret", headers=OP, json={"text": "일시정지"}
        ).json()
        assert voice["dataOrigin"] == "simulation"
        assert voice["executed"] is False


def test_restart_does_not_relabel_historical_sessions_and_blocks_other_mode(settings):
    with TestClient(create_app(settings)) as client:
        old = Flow(client)
        identifier = old.id
    with TestClient(
        create_app(replace(settings, mode="hardware"), device=FakeHardware())
    ) as client:
        session = client.get(f"/api/v1/sessions/{identifier}", headers=OP).json()
        assert session["dataOrigin"] == session["executionMode"] == "simulation"
        assert all(e["dataOrigin"] == "simulation" for e in session["events"])
        for command in ("resume", "startExecution"):
            response = client.post(
                f"/api/v1/sessions/{identifier}/commands",
                headers=OP,
                json={
                    "requestId": command,
                    "expectedRevision": session["revision"],
                    "command": {"type": command},
                },
            )
            assert response.status_code == 409
            assert response.json()["error"]["code"] == "EXECUTION_MODE_MISMATCH"
        response = client.post(
            f"/api/v1/sessions/{identifier}/commands",
            headers=OP,
            json={
                "requestId": "cancel-old-mode",
                "expectedRevision": session["revision"],
                "command": {"type": "cancel"},
            },
        )
        assert response.status_code == 200
        assert response.json()["dataOrigin"] == "simulation"
        assert Flow(client).get()["dataOrigin"] == "hardware"


def test_hardware_uses_noninteractive_root_owned_helper_and_never_fakes_failed_read():
    device = HardwareDevice()
    with patch(
        "app.adapters.subprocess.run", return_value=CompletedProcess([], 0, "aa\nbb 2\n42.9\n")
    ) as run:
        assert device._read_distance() == 42.9
        assert run.call_args.args[0] == [
            "/usr/bin/sudo",
            "-n",
            "/usr/local/libexec/handson/ultrasonic_once",
        ]
        assert run.call_args.kwargs["timeout"] == 2
    with patch("app.adapters.subprocess.run", side_effect=PermissionError("GPIO denied")):
        report = device.read({}, Clock(), 1)
        assert report["dataOrigin"] == "hardware"
        assert report["connection"] == "error"
        assert report["sensors"][0]["readings"][0]["value"] is None
        assert report["sensors"][1]["status"] == "error"


def test_device_origin_must_match_configured_mode(settings):
    with pytest.raises(ValueError, match="Device origin"):
        with TestClient(create_app(replace(settings, mode="hardware"), device=SimulatedDevice())):
            pass
