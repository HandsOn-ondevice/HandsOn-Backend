from copy import deepcopy
from datetime import timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import EX, OP, Flow


class ResumeFlow(Flow):
    def __init__(self, client):
        self.client = client
        response = client.post(
            "/api/v1/sessions",
            headers=OP,
            json={"requestId": self.key(), "resumePolicyVersion": "2.0"},
        )
        assert response.status_code == 201, response.text
        self.id = response.json()["sessionId"]

    def confirmation(self, **override):
        session = self.get()
        cursor = (session.get("execution") or {}).get("cursor")
        return {
            "holdId": session["hold"]["holdId"],
            "cursorId": cursor["cursorId"] if cursor else None,
            "conditionsConfirmed": True,
            "installationConfirmed": True,
            "confirmedAt": self.client.app.state.service.clock.iso(),
            **override,
        }


def code(response):
    return response.json()["error"]["code"]


def test_pause_resume_same_cursor_records_confirmation_and_inline_check(client):
    flow = ResumeFlow(client)
    flow.start()
    flow.sample()
    flow.complete()
    cursor = flow.get()["execution"]["cursor"]
    flow.command("pause")
    held = flow.get()
    assert held["hold"]["allowedCommands"] == ["resume", "cancel"]
    assert held["hold"]["requiresConfirmation"] is True
    assert (
        client.get("/api/v1/home/student", headers=OP).json()["ongoingSession"]["phase"] == "held"
    )
    assert code(flow.command("resume", expected=422)) == "RESUME_CONFIRMATION_REQUIRED"
    flow.command("resume", confirmation=flow.confirmation())
    session = flow.get()
    assert session["phase"] == "running" and session["execution"]["cursor"] == cursor
    assert session["hold"]["resolvedAt"]
    assert sum(a["status"] == "valid" for a in session["execution"]["attempts"]) == 1
    assert session["resumeChecks"][-1]["status"] == "passed"
    evidence = next(e for e in session["evidence"] if e["action"] == "resumeConfirmed")
    assert evidence["actorId"] == "operator-01" and evidence["holdId"] == held["hold"]["holdId"]
    assert evidence["cursorId"] == cursor["cursorId"]
    # There is no accepted reading for the new cursor until explicit remeasurement.
    flow.sample()
    flow.complete()
    assert sum(a["status"] == "valid" for a in flow.get()["execution"]["attempts"]) == 2


@pytest.mark.parametrize(
    "override,expected,status",
    [
        ({"conditionsConfirmed": False}, "RESUME_CONFIRMATION_REQUIRED", 422),
        ({"installationConfirmed": False}, "RESUME_CONFIRMATION_REQUIRED", 422),
        ({"holdId": "hold-other"}, "RESUME_CONFIRMATION_MISMATCH", 409),
        ({"cursorId": "cursor-other"}, "RESUME_CONFIRMATION_MISMATCH", 409),
    ],
)
def test_invalid_confirmation_rejected_before_read(client, override, expected, status):
    flow = ResumeFlow(client)
    flow.start()
    flow.command("pause")
    confirmation = flow.confirmation(**override)
    with patch.object(
        client.app.state.service.device, "read", side_effect=AssertionError("no read")
    ):
        assert code(flow.command("resume", confirmation=confirmation, expected=status)) == expected
    assert flow.get()["phase"] == "held"


@pytest.mark.parametrize("offset", [-31, 6])
def test_confirmation_expired_or_future(client, offset):
    flow = ResumeFlow(client)
    flow.start()
    flow.command("pause")
    clock = client.app.state.service.clock
    at = (clock.now() + timedelta(seconds=offset)).isoformat()
    assert (
        code(flow.command("resume", confirmation=flow.confirmation(confirmedAt=at), expected=423))
        == "RESUME_CONFIRMATION_EXPIRED"
    )


def test_failed_inline_check_stays_held_and_new_request_can_resume(client):
    flow = ResumeFlow(client)
    flow.start()
    flow.command("pause")
    flow.scenario("disconnected")
    confirmation = flow.confirmation()
    response = flow.command("resume", confirmation=confirmation, expected=423)
    assert code(response) == "SENSOR_DISCONNECTED"
    session = flow.get()
    assert session["phase"] == "held" and session["resumeChecks"][-1]["status"] == "failed"
    flow.scenario("normal")
    flow.command("resume", confirmation=flow.confirmation())
    assert flow.get()["phase"] == "running"


def test_automatic_hold_before_first_sample_has_resume_path(client):
    flow = ResumeFlow(client)
    flow.start()
    cursor = flow.get()["execution"]["cursor"]
    flow.scenario("disconnected")
    assert flow.get()["hold"]["allowedCommands"] == ["resume", "cancel"]
    assert flow.get()["execution"]["attempts"] == []
    flow.scenario("normal")
    flow.command("resume", confirmation=flow.confirmation())
    assert flow.get()["execution"]["cursor"] == cursor
    flow.sample()
    flow.complete()


def test_sensor_failure_with_attempt_requires_confirmed_recovery_and_remeasurement(client):
    flow = ResumeFlow(client)
    flow.start()
    attempt = flow.sample()
    flow.scenario("disconnected")
    held = flow.get()
    assert held["hold"]["allowedCommands"] == ["requestRecovery", "cancel"]
    assert held["hold"]["nextSampleCommand"] == "requestRecoveryRemeasurement"
    cursor = held["execution"]["cursor"]["cursorId"]
    assert (
        code(flow.command("resume", confirmation=flow.confirmation(), expected=409))
        == "HOLD_ACTION_NOT_ALLOWED"
    )
    flow.scenario("normal")
    assert (
        code(
            flow.command(
                "requestRecovery",
                cursorId=cursor,
                blockedAttemptId=attempt["attemptId"],
                expected=422,
            )
        )
        == "RESUME_CONFIRMATION_REQUIRED"
    )
    flow.command(
        "requestRecovery",
        cursorId=cursor,
        blockedAttemptId=attempt["attemptId"],
        confirmation=flow.confirmation(),
    )
    session = flow.wait()
    assert session["phase"] == "running"
    recovery = session["execution"]["recoveries"][-1]
    assert recovery["confirmationEvidenceId"]
    assert (
        code(flow.command("requestExecutionSample", cursorId=cursor, expected=409))
        == "REMEASUREMENT_REQUIRED"
    )
    flow.command("requestRecoveryRemeasurement", cursorId=cursor, recoveryId=recovery["recoveryId"])
    flow.wait()
    flow.complete()
    assert sum(a["status"] == "valid" for a in flow.get()["execution"]["attempts"]) == 1


def test_unknown_hold_without_attempt_falls_back_to_confirmed_resume(client):
    from app import engine

    flow = ResumeFlow(client)
    flow.start()
    svc = client.app.state.service
    with svc.db.transaction() as db:
        session = svc._get(db, "session", flow.id)
        engine.hold(
            session, svc.clock, "unknown-hold", {"code": "NEW_SENSOR_REASON", "message": "새 보류"}
        )
        engine.touch(session, svc.clock)
        svc.db.put(db, "session", flow.id, session)
    assert flow.get()["hold"]["allowedCommands"][0] == "resume"
    flow.command("resume", confirmation=flow.confirmation())


def test_lost_resume_response_replays_without_second_check_and_old_hold_rejected(client):
    flow = ResumeFlow(client)
    flow.start()
    flow.command("pause")
    confirmation = flow.confirmation()
    payload = {
        "requestId": "resume-lost",
        "expectedRevision": flow.get()["revision"],
        "command": {"type": "resume", "confirmation": confirmation},
    }
    url = f"/api/v1/sessions/{flow.id}/commands"
    first = client.post(url, headers={**OP, "Idempotency-Key": "resume-lost"}, json=payload)
    assert first.status_code == 200, first.text
    with patch("app.engine.apply_command", side_effect=AssertionError("no repeated command")):
        replay = client.post(url, headers={**OP, "Idempotency-Key": "resume-lost"}, json=payload)
    assert replay.status_code == 200 and replay.json() == first.json()
    assert replay.headers["X-Idempotent-Replay"] == "true"
    flow.command("pause")
    assert (
        code(flow.command("resume", confirmation=confirmation, expected=409))
        == "RESUME_CONFIRMATION_MISMATCH"
    )
    changed = deepcopy(payload)
    changed["command"]["confirmation"]["holdId"] = flow.get()["hold"]["holdId"]
    assert code(client.post(url, headers=OP, json=changed)) == "REQUEST_CONFLICT"
    assert (
        code(flow.command("resume", confirmation=flow.confirmation(), revision=0, expected=409))
        == "REVISION_CONFLICT"
    )
    assert client.post(url, headers=EX, json=payload).status_code == 403


def test_restart_invalidates_old_confirmation_and_preserves_cursor(settings):
    with TestClient(create_app(settings)) as client:
        flow = ResumeFlow(client)
        flow.start()
        flow.sample()
        flow.complete()
        flow.command("pause")
        old = flow.confirmation()
        cursor = flow.get()["execution"]["cursor"]
    with TestClient(create_app(settings)) as client:
        flow.client = client
        assert flow.get()["holdReason"]["code"] == "SERVICE_RESTARTED"
        assert (
            code(flow.command("resume", confirmation=old, expected=409))
            == "RESUME_CONFIRMATION_MISMATCH"
        )
        flow.command("resume", confirmation=flow.confirmation())
        assert flow.get()["execution"]["cursor"] == cursor
        assert sum(a["status"] == "valid" for a in flow.get()["execution"]["attempts"]) == 1


def test_restart_during_preparation_cannot_skip_human_checks(settings):
    with TestClient(create_app(settings)) as client:
        flow = ResumeFlow(client)
    with TestClient(create_app(settings)) as client:
        flow.client = client
        flow.command("resume", confirmation=flow.confirmation())
        assert flow.get()["phase"] == "preparing"
        assert code(flow.command("completePreparation", expected=409)) == "PREPARATION_INCOMPLETE"


def test_legacy_resume_replay_fingerprint_and_confirmation_compatibility(client):
    flow = Flow(client)
    flow.start()
    flow.command("pause")
    # Seed exactly the fingerprint shape recorded before confirmation existed.
    payload = {
        "requestId": "old-resume",
        "expectedRevision": flow.get()["revision"],
        "command": {"type": "resume"},
    }
    snapshot = flow.get()
    svc = client.app.state.service
    svc.mutate(
        "operator-01",
        "old-resume",
        f"session.command:{flow.id}",
        payload,
        lambda db: (200, snapshot),
    )
    replay = client.post(f"/api/v1/sessions/{flow.id}/commands", headers=OP, json=payload)
    assert replay.status_code == 200 and replay.headers["X-Idempotent-Replay"] == "true"
    flow.command("resume")
    assert flow.get()["phase"] == "running"


def test_resume_actuator_failure_preserves_confirmation_without_claiming_resume(client):
    flow = ResumeFlow(client)
    flow.start()
    flow.command("pause")
    confirmation = flow.confirmation()
    with patch.object(
        client.app.state.service.device,
        "set_led",
        return_value={"success": False, "state": "unknown", "dataOrigin": "simulation"},
    ):
        assert (
            code(flow.command("resume", confirmation=confirmation, expected=423))
            == "ACTUATOR_FAILURE"
        )
    session = flow.get()
    assert session["phase"] == "held"
    assert session["resumeChecks"][-1]["status"] == "passed"
    assert any(e["action"] == "resumeConfirmed" for e in session["evidence"])
    assert not any(e["type"] == "sessionResumed" for e in session["events"])
    sequences = [e["eventSequence"] for e in session["events"]]
    assert sequences == list(range(1, len(sequences) + 1))
