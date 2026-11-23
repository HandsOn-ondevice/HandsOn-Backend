import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import OP, Flow


def test_three_measurements_need_explicit_confirmation(flow, client):
    flow.start()
    assert flow.get()["dataOrigin"] == "simulation"
    for index in range(1, 4):
        a = flow.sample()
        assert a["status"] == "ready"
        assert a["cursor"]["trialIndex"] == index
        time.sleep(0.02)
        assert flow.get()["execution"]["cursor"]["trialIndex"] == index
        flow.complete()
    s = flow.get()
    assert s["phase"] == "completed"
    assert s["execution"]["cursor"] is None
    assert sum(a["status"] == "valid" for a in s["execution"]["attempts"]) == 3
    assert s["actuator"]["state"] == "off"
    assert (
        len(
            [
                e
                for e in s["evidence"]
                if e["kind"] == "human" and e["action"] == "measurementConfirmed"
            ]
        )
        == 3
    )
    assert client.get(f"/api/v1/results/{flow.id}", headers=OP).json()["completedCycles"] == 3
    assert client.get("/api/v1/home/student", headers=OP).json()["recentResults"]


def test_preparation_possible_without_sensor_but_start_blocked(flow):
    flow.scenario("disconnected")
    flow.prepare()
    flow.command("startDeviceCheck")
    s = flow.wait()
    assert s["phase"] == "awaitingDeviceCheck"
    assert s["deviceChecks"][-1]["status"] == "failed"
    flow.command("startExecution", expected=409)
    assert not flow.get()["checks"][-1]["checked"]


@pytest.mark.parametrize(
    "scenario,code",
    [
        ("disconnected", "SENSOR_DISCONNECTED"),
        ("timeout", "SENSOR_TIMEOUT"),
        ("stale", "SENSOR_STALE"),
        ("frozen", "SENSOR_STALE"),
        ("outOfRange", "DISTANCE_OUT_OF_RANGE"),
        ("error", "SENSOR_ERROR"),
        ("invalidUnit", "INVALID_READING"),
        ("nullValue", "INVALID_READING"),
        ("futureTimestamp", "INVALID_READING_TIME"),
    ],
)
def test_bad_sensor_values_cannot_advance(flow, scenario, code):
    flow.start()
    a = flow.sample()
    flow.scenario(scenario)
    s = flow.get()
    assert s["phase"] == "held"
    assert s["holdReason"]["code"] == code
    flow.complete(expected=409)
    assert flow.get()["execution"]["cursor"] == a["cursor"]
    assert not any(x["status"] == "valid" for x in flow.get()["execution"]["attempts"])


def test_stale_confirmation_persists_hold(flow, clock):
    flow.start()
    flow.sample()
    clock.offset += 31
    response = flow.complete(expected=423)
    assert response.json()["error"]["code"] == "SENSOR_STALE"
    assert flow.get()["phase"] == "held"


def test_recovery_requires_new_measurement_and_preserves_failed_attempt(flow):
    flow.start()
    old = flow.sample()
    flow.scenario("timeout")
    flow.scenario("normal")
    flow.command(
        "requestRecovery", cursorId=old["cursor"]["cursorId"], blockedAttemptId=old["attemptId"]
    )
    s = flow.wait()
    assert s["phase"] == "running"
    recovery = s["execution"]["recoveries"][-1]
    assert recovery["status"] == "recovered"
    flow.complete(expected=409)
    flow.command(
        "requestRecoveryRemeasurement",
        cursorId=old["cursor"]["cursorId"],
        recoveryId=recovery["recoveryId"],
    )
    fresh = flow.wait()["execution"]["attempts"][-1]
    assert fresh["purpose"] == "remeasurement"
    flow.complete()
    s = flow.get()
    assert s["execution"]["cursor"]["trialIndex"] == 2
    assert (
        next(a for a in s["execution"]["attempts"] if a["attemptId"] == old["attemptId"])["status"]
        == "held"
    )
    assert len(s["execution"]["attempts"]) == 3


def test_failed_recovery_stays_held(flow):
    flow.start()
    a = flow.sample()
    flow.scenario("error")
    flow.command(
        "requestRecovery", cursorId=a["cursor"]["cursorId"], blockedAttemptId=a["attemptId"]
    )
    s = flow.wait()
    assert s["phase"] == "held"
    assert s["execution"]["recoveries"][-1]["status"] == "failed"


def test_idempotency_replay_and_payload_conflicts(flow, client):
    body = {
        "requestId": "check-one",
        "expectedRevision": 0,
        "command": {"type": "setPreparationCheck", "checkId": "materials", "checked": True},
    }
    url = f"/api/v1/sessions/{flow.id}/commands"
    first = client.post(url, headers=OP, json=body)
    replay = client.post(url, headers=OP, json=body)
    assert first.json() == replay.json()
    assert replay.headers["X-Idempotent-Replay"] == "true"
    assert flow.get()["revision"] == 1
    body["command"]["checked"] = False
    assert client.post(url, headers=OP, json=body).json()["error"]["code"] == "REQUEST_CONFLICT"
    flow.command("setPreparationCheck", revision=0, checkId="device", checked=True, expected=409)
    assert flow.get()["revision"] == 1


def test_replayed_create_does_not_allocate_second_session(client):
    request = {"requestId": "start-001"}
    a = client.post("/api/v1/sessions", headers=OP, json=request)
    b = client.post("/api/v1/sessions", headers=OP, json=request)
    assert a.json() == b.json()
    assert len(client.get("/api/v1/sessions", headers=OP).json()) == 1
    assert (
        client.post("/api/v1/sessions", headers=OP, json={"requestId": "new"}).json()["error"][
            "code"
        ]
        == "DEVICE_BUSY"
    )


def test_wrong_cursor_and_attempt_never_complete(flow):
    flow.start()
    flow.sample()
    flow.command(
        "completeExecutionStep", cursorId="other-cursor", sampleAttemptId="other", expected=409
    )
    flow.command(
        "completeExecutionStep",
        cursorId=flow.get()["execution"]["cursor"]["cursorId"],
        sampleAttemptId="other",
        expected=409,
    )
    assert flow.get()["execution"]["cursor"]["trialIndex"] == 1


def test_cancel_ignores_late_background_result(flow):
    flow.prepare()
    flow.command("startDeviceCheck")
    flow.command("cancel")
    revision = flow.get()["revision"]
    time.sleep(0.3)
    assert flow.get()["phase"] == "cancelled"
    assert flow.get()["revision"] == revision


def test_pause_resume_does_not_accept_previous_measurement(flow):
    flow.start()
    old = flow.sample()
    flow.command("pause")
    flow.command("resume")
    flow.complete(expected=409)
    fresh = flow.sample()
    assert fresh["attemptId"] != old["attemptId"]
    flow.complete()


def test_check_expiration_requires_recheck(flow, clock):
    flow.prepare()
    flow.command("startDeviceCheck")
    flow.wait()
    clock.offset += 31
    response = flow.command("startExecution", expected=423)
    assert response.json()["error"]["code"] == "CHECK_EXPIRED"
    assert flow.get()["phase"] == "awaitingDeviceCheck"
    assert not flow.get()["checks"][-1]["checked"]


def test_restart_preserves_cursor_and_requires_new_sample(settings):
    with TestClient(create_app(settings)) as c:
        f = Flow(c)
        f.start()
        f.sample()
        f.complete()
        old = f.get()
        identifier = f.id
    with TestClient(create_app(settings)) as c:
        s = c.get(f"/api/v1/sessions/{identifier}", headers=OP).json()
        assert s["phase"] == "held"
        assert s["execution"]["cursor"] == old["execution"]["cursor"]
        assert len(s["evidence"]) == len(old["evidence"])
        assert s["holdReason"]["code"] == "SERVICE_RESTARTED"
        body = {
            "requestId": "resume-after-restart",
            "expectedRevision": s["revision"],
            "command": {"type": "resume"},
        }
        resumed = c.post(f"/api/v1/sessions/{identifier}/commands", headers=OP, json=body).json()
        assert resumed["phase"] == "running"
        assert sum(a["status"] == "valid" for a in resumed["execution"]["attempts"]) == 1


def test_heartbeat_expiration_pauses_work(tmp_path, clock):
    with TestClient(create_app(Settings(data_dir=tmp_path, heartbeat_timeout=1), clock)) as c:
        f = Flow(c)
        f.start()
        clock.offset += 2
        for _ in range(60):
            if f.get()["phase"] == "held":
                break
            time.sleep(0.01)
        assert f.get()["holdReason"]["code"] == "CLIENT_DISCONNECTED"


def test_led_failure_cannot_report_completion(flow):
    flow.start()
    flow.sample()
    flow.scenario("normal", ledFailure=True)
    assert flow.get()["phase"] == "held"
    assert flow.get()["actuator"]["state"] == "unknown"
    assert flow.get()["execution"]["cursor"]["trialIndex"] == 1


def test_storage_failure_is_503_and_does_not_commit(flow, client, monkeypatch):
    before = flow.get()
    svc = client.app.state.service
    original = svc.db.put

    def failing_write(db, kind, identifier, data):
        if kind == "session":
            raise sqlite3.OperationalError("simulated disk failure")
        return original(db, kind, identifier, data)

    monkeypatch.setattr(svc.db, "put", failing_write)
    response = flow.command("setPreparationCheck", checkId="materials", checked=True, expected=503)
    assert response.json()["error"]["code"] == "STORAGE_UNAVAILABLE"
    assert flow.get() == before


def test_ambiguous_voice_requires_resolution_and_cannot_advance(flow, client):
    flow.start()
    old = flow.sample()
    for text in ["아직 완료하지 않았어", "그거 해줘", "센서 확인하지 말고 다음으로 가"]:
        r = client.post(
            f"/api/v1/sessions/{flow.id}/voice/interpret", headers=OP, json={"text": text}
        )
        assert r.json()["intent"] == "clarification"
        assert r.json()["executed"] is False
    flow.command(
        "requestVoiceClarification", cursorId=old["cursor"]["cursorId"], utterance="다시 해줘"
    )
    flow.complete(expected=422)
    pending = flow.get()["execution"]["pendingVoice"]
    flow.command("resolveVoiceClarification", commandId=pending["commandId"], choice="remeasure")
    fresh = flow.wait()["execution"]["attempts"][-1]
    assert fresh["cursor"] == old["cursor"] and fresh["attemptId"] != old["attemptId"]


def test_equal_numeric_values_are_new_samples(flow):
    flow.start()
    a = flow.sample()
    b = flow.sample()
    ra = a["report"]["diagnostics"]["sensors"][0]["readings"][0]
    rb = b["report"]["diagnostics"]["sensors"][0]["readings"][0]
    assert ra["value"] == rb["value"]
    assert rb["sampleSequence"] > ra["sampleSequence"]
    assert b["status"] == "ready"


def test_recovery_can_retry_using_original_failure(flow):
    flow.start()
    old = flow.sample()
    flow.scenario("timeout")
    fields = {"cursorId": old["cursor"]["cursorId"], "blockedAttemptId": old["attemptId"]}
    flow.command("requestRecovery", **fields)
    assert flow.wait()["execution"]["recoveries"][-1]["status"] == "failed"
    flow.scenario("normal")
    flow.command("requestRecovery", **fields)
    s = flow.wait()
    assert s["execution"]["recoveries"][-1]["status"] == "recovered"
    assert len(s["execution"]["recoveries"]) == 2
    assert not any(a["status"] == "valid" for a in s["execution"]["attempts"])


def test_only_one_concurrent_revision_wins(flow, client):
    from concurrent.futures import ThreadPoolExecutor

    url = f"/api/v1/sessions/{flow.id}/commands"

    def send(check):
        return client.post(
            url,
            headers=OP,
            json={
                "requestId": f"parallel-{check}",
                "expectedRevision": 0,
                "command": {"type": "setPreparationCheck", "checkId": check, "checked": True},
            },
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, ["materials", "device"]))
    assert sorted(results) == [200, 409]
    assert flow.get()["revision"] == 1


def test_final_led_off_failure_does_not_commit_last_measurement(settings):
    from app.adapters import SimulatedDevice

    class FailsOnOff(SimulatedDevice):
        fail = False

        def set_led(self, state, config):
            if self.fail and not state:
                return {"success": False, "state": "unknown", "dataOrigin": "simulation"}
            return super().set_led(state, config)

    device = FailsOnOff()
    with TestClient(create_app(settings, device=device)) as c:
        f = Flow(c)
        f.start()
        for _ in range(2):
            f.sample()
            f.complete()
        f.sample()
        device.fail = True
        f.complete(expected=423)
        s = f.get()
        assert s["phase"] == "held"
        assert s["execution"]["cursor"]["trialIndex"] == 3
        assert sum(a["status"] == "valid" for a in s["execution"]["attempts"]) == 2
        assert not any(e["type"] == "sessionCompleted" for e in s["events"])
        device.fail = False
        f.command("resume")
        f.sample()
        f.complete()
        assert f.get()["phase"] == "completed"


def test_background_job_failure_is_held_and_reported(flow, client, monkeypatch):
    flow.start()
    from app import engine

    def failing_job(*args):
        raise RuntimeError("measurement processor failed")

    monkeypatch.setattr(engine, "finish_job", failing_job)
    flow.command("requestExecutionSample", cursorId=flow.get()["execution"]["cursor"]["cursorId"])
    s = flow.wait()
    assert s["phase"] == "held"
    assert s["holdReason"]["code"] == "JOB_FAILED"
    assert client.get("/api/v1/system/health").json()["components"]["jobs"] == "error"


def test_restart_during_pending_check_does_not_apply_old_job(settings):
    with TestClient(create_app(settings)) as c:
        f = Flow(c)
        f.prepare()
        f.command("startDeviceCheck")
        identifier = f.id
    with TestClient(create_app(settings)) as c:
        s = c.get(f"/api/v1/sessions/{identifier}", headers=OP).json()
        assert s["phase"] == "held"
        assert s["pendingJob"] is None
        assert s["deviceChecks"][-1]["status"] == "failed"
        time.sleep(0.25)
        assert c.get(f"/api/v1/sessions/{identifier}", headers=OP).json()["phase"] == "held"
