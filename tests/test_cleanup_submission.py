from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import EX, OP, Flow
from tests.test_hardware_provenance import FakeHardware


class SubmissionFlow(Flow):
    def __init__(self, client):
        self.client = client
        response = client.post(
            "/api/v1/sessions",
            headers=OP,
            json={"requestId": self.key(), "workflowVersion": "2.0"},
        )
        assert response.status_code == 201, response.text
        self.id = response.json()["sessionId"]

    def finish(self):
        self.start()
        for _ in range(3):
            self.sample()
            self.complete()
        return self.get()

    def clean(self):
        for check in ("powerOff", "cables", "storage"):
            self.command("setCleanupCheck", checkId=check, checked=True)


def code(response):
    return response.json()["error"]["code"]


def test_submission_publication_preview_and_legacy_compatibility(client):
    flow = SubmissionFlow(client)
    session = flow.finish()
    assert session["phase"] == "awaitingCleanup"
    assert session["execution"]["cursor"] is None
    assert flow.client.get("/api/v1/home/expert", headers=EX).json()["results"] == []
    assert (
        client.get(f"/api/v1/results/{flow.id}", headers=OP).json()["publicationStatus"]
        == "preview"
    )
    for suffix in (
        f"results/{flow.id}",
        f"sessions/{flow.id}",
        f"sessions/{flow.id}/export",
        f"sessions/{flow.id}/history",
    ):
        assert client.get(f"/api/v1/{suffix}", headers=EX).status_code == 404
    assert client.get("/api/v1/sessions", headers=EX).json() == []
    review = client.post(
        f"/api/v1/results/{flow.id}/reviews",
        headers=EX,
        json={"requestId": "review-early", "decision": "approved", "comment": "검토"},
    )
    assert review.status_code == 409
    assert code(flow.command("submitResult", expected=422)) == "CLEANUP_INCOMPLETE"
    assert (
        code(flow.command("setCleanupCheck", checkId="storage", checked=True, expected=422))
        == "CLEANUP_CHECK_ORDER"
    )
    flow.clean()
    submitted = flow.command("submitResult").json()
    assert submitted["phase"] == "completed"
    assert submitted["submission"]["resultId"] == submitted["resultId"] == flow.id
    assert submitted["submittedAt"]
    result = client.get(f"/api/v1/results/{flow.id}", headers=EX).json()
    assert result["id"] == flow.id and result["completedCycles"] == 3
    assert client.get("/api/v1/home/expert", headers=EX).json()["results"][0]["id"] == flow.id
    assert (
        client.get("/api/v1/home/student", headers=OP).json()["recentResults"][0]["id"] == flow.id
    )
    assert client.get(f"/api/v1/sessions/{flow.id}/export", headers=EX).status_code == 200
    # A client omitting workflowVersion keeps the existing last-step completion behavior.
    legacy = Flow(client)
    legacy.start()
    for _ in range(3):
        legacy.sample()
        legacy.complete()
    assert legacy.get()["phase"] == "completed"
    assert client.get(f"/api/v1/results/{legacy.id}", headers=EX).status_code == 200


def test_failed_final_stop_preserves_measurements_and_can_retry(client):
    flow = SubmissionFlow(client)
    flow.start()
    for _ in range(2):
        flow.sample()
        flow.complete()
    flow.sample()
    svc = client.app.state.service
    original = svc.device.set_led

    def fail_off(state, config):
        return {"success": False, "state": "unknown", "dataOrigin": "simulation"}

    with patch.object(svc.device, "set_led", side_effect=fail_off):
        response = flow.complete(expected=423)
    assert code(response) == "CLEANUP_OUTPUT_FAILED"
    session = flow.get()
    assert session["phase"] == "awaitingCleanup"
    assert sum(a["status"] == "valid" for a in session["execution"]["attempts"]) == 3
    assert session["cleanup"]["attempts"][-1]["status"] == "failed"
    assert (
        code(flow.command("setCleanupCheck", checkId="powerOff", checked=True, expected=423))
        == "CLEANUP_OUTPUT_REQUIRED"
    )
    with patch.object(svc.device, "set_led", side_effect=fail_off):
        assert code(flow.command("requestCleanup", expected=423)) == "CLEANUP_OUTPUT_FAILED"
    with patch.object(svc.device, "set_led", side_effect=original):
        flow.command("requestCleanup")
    session = flow.get()
    assert [a["status"] for a in session["cleanup"]["attempts"]] == ["failed", "failed", "passed"]
    flow.clean()
    flow.command("submitResult")


def test_expiration_before_poweroff_and_no_devices_after_release(client, clock):
    flow = SubmissionFlow(client)
    flow.finish()
    clock.offset += 31
    assert (
        code(flow.command("setCleanupCheck", checkId="powerOff", checked=True, expected=423))
        == "CLEANUP_OUTPUT_EXPIRED"
    )
    flow.command("requestCleanup")
    flow.command("setCleanupCheck", checkId="powerOff", checked=True)
    clock.offset += 3600
    svc = client.app.state.service
    with (
        patch.object(
            svc.device, "set_led", side_effect=AssertionError("must not touch released device")
        ),
        patch.object(svc.device, "read", side_effect=AssertionError("must not read after release")),
    ):
        assert code(flow.command("requestCleanup", expected=409)) == "CLEANUP_DEVICE_RELEASED"
        flow.command("setCleanupCheck", checkId="cables", checked=True)
        flow.command("setCleanupCheck", checkId="storage", checked=True)
        flow.command("submitResult")


def test_device_lease_and_cancelling_old_cleanup_does_not_stop_new_session(client):
    old = SubmissionFlow(client)
    old.finish()
    busy = client.post("/api/v1/sessions", headers=OP, json={"requestId": "busy"})
    assert code(busy) == "DEVICE_BUSY"
    old.command("setCleanupCheck", checkId="powerOff", checked=True)
    new = Flow(client)
    new.start()
    with patch.object(
        client.app.state.service.device,
        "set_led",
        side_effect=AssertionError("old session must not stop new session"),
    ):
        old.command("cancel")
    assert new.get()["phase"] == "running"
    assert client.get("/api/v1/home/student", headers=OP).json()["ongoingSession"]["id"] == new.id


def test_lost_submit_response_replay_and_parallel_submit(client):
    flow = SubmissionFlow(client)
    flow.finish()
    flow.clean()
    payload = {
        "requestId": "submit-once",
        "expectedRevision": flow.get()["revision"],
        "command": {"type": "submitResult"},
    }
    url = f"/api/v1/sessions/{flow.id}/commands"
    first = client.post(url, headers={**OP, "Idempotency-Key": "submit-once"}, json=payload)
    replay = client.post(url, headers={**OP, "Idempotency-Key": "submit-once"}, json=payload)
    assert replay.status_code == 200 and replay.json() == first.json()
    assert replay.headers["X-Idempotent-Replay"] == "true"
    changed = deepcopy(payload)
    changed["expectedRevision"] += 1
    assert code(client.post(url, headers=OP, json=changed)) == "REQUEST_CONFLICT"
    assert code(flow.command("submitResult", expected=409)) == "ALREADY_SUBMITTED"
    assert len([e for e in flow.get()["events"] if e["type"] == "resultSubmitted"]) == 1
    other = SubmissionFlow(client)
    other.finish()
    other.clean()
    revision = other.get()["revision"]

    def submit(index):
        return client.post(
            f"/api/v1/sessions/{other.id}/commands",
            headers=OP,
            json={
                "requestId": f"parallel-{index}",
                "expectedRevision": revision,
                "command": {"type": "submitResult"},
            },
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, range(2)))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert len([e for e in other.get()["events"] if e["type"] == "resultSubmitted"]) == 1


@pytest.mark.parametrize("released", [False, True])
def test_cleanup_resume_after_server_restart(settings, released):
    with TestClient(create_app(settings)) as client:
        flow = SubmissionFlow(client)
        flow.finish()
        if released:
            flow.clean()
        identifier = flow.id
        old_attempt = flow.get()["cleanup"]["attempts"][-1]["attemptId"]
    with TestClient(create_app(settings)) as client:
        flow.client = client
        session = flow.get()
        assert session["sessionId"] == identifier
        assert session["phase"] == ("readyToSubmit" if released else "awaitingCleanup")
        assert session["cleanup"]["attempts"][-1]["attemptId"] == old_attempt
        if not released:
            assert (
                code(
                    flow.command("setCleanupCheck", checkId="powerOff", checked=True, expected=423)
                )
                == "CLEANUP_OUTPUT_EXPIRED"
            )
            flow.command("requestCleanup")
            flow.clean()
        flow.command("submitResult")


def test_roles_ownership_revisions_and_premature_submission(client):
    flow = SubmissionFlow(client)
    assert code(flow.command("submitResult", expected=409)) == "INVALID_STATE"
    response = client.post(
        f"/api/v1/sessions/{flow.id}/commands",
        headers=EX,
        json={
            "requestId": "expert-submit",
            "expectedRevision": flow.get()["revision"],
            "command": {"type": "submitResult"},
        },
    )
    assert response.status_code == 403
    flow.finish()
    assert code(flow.command("requestCleanup", revision=0, expected=409)) == "REVISION_CONFLICT"
    assert (
        code(flow.command("setCleanupCheck", checkId="powerOff", checked=False, expected=409))
        == "CLEANUP_CHECK_IRREVERSIBLE"
    )
    svc = client.app.state.service
    with svc.db.transaction() as db:
        session = svc._get(db, "session", flow.id)
        session["operatorId"] = "another-operator"
        svc.db.put(db, "session", flow.id, session)
    assert client.get(f"/api/v1/sessions/{flow.id}", headers=OP).status_code == 403


def test_hardware_origin_and_result_persists_with_disconnected_sensor(settings):
    device = FakeHardware()
    with TestClient(create_app(replace(settings, mode="hardware"), device=device)) as client:
        flow = SubmissionFlow(client)
        flow.finish()
        flow.clean()
        with (
            patch.object(device, "read", side_effect=AssertionError("sensor disconnected")),
            patch.object(device, "set_led", side_effect=AssertionError("device disconnected")),
        ):
            submitted = flow.command("submitResult").json()
        assert submitted["dataOrigin"] == "hardware"
        assert submitted["cleanup"]["attempts"][-1]["response"]["dataOrigin"] == "hardware"
        assert (
            client.get(f"/api/v1/results/{flow.id}", headers=EX).json()["dataOrigin"] == "hardware"
        )


def test_submission_rejects_missing_measurement_evidence(client):
    flow = SubmissionFlow(client)
    flow.finish()
    flow.clean()
    svc = client.app.state.service
    with svc.db.transaction() as db:
        session = svc._get(db, "session", flow.id)
        session["evidence"] = [
            e for e in session["evidence"] if e["action"] != "measurementAccepted"
        ]
        svc.db.put(db, "session", flow.id, session)
    assert code(flow.command("submitResult", expected=422)) == "MEASUREMENTS_INCOMPLETE"
    assert flow.get()["phase"] == "readyToSubmit"
    assert client.get("/api/v1/home/expert", headers=EX).json()["results"] == []


def test_legacy_create_request_fingerprint_survives_upgrade(client):
    from app.models import CreateSession

    flow = Flow(client)
    # Existing databases fingerprint the creation payload without workflowVersion.
    svc = client.app.state.service
    request = CreateSession(requestId="pre-upgrade-replay")
    payload = request.model_dump(
        exclude={"followProcedureSteps", "workflowVersion", "resumePolicyVersion"}
    )
    snapshot = flow.get()
    svc.mutate(
        "operator-01", request.requestId, "session.create", payload, lambda db: (201, snapshot)
    )
    response = client.post("/api/v1/sessions", headers=OP, json={"requestId": request.requestId})
    assert response.status_code == 201
    assert response.headers["X-Idempotent-Replay"] == "true"
    assert response.json()["sessionId"] == flow.id


def test_failed_cleanup_cancel_does_not_reopen_measurement(client):
    flow = SubmissionFlow(client)
    flow.finish()
    with patch.object(
        client.app.state.service.device,
        "set_led",
        return_value={"success": False, "state": "unknown", "dataOrigin": "simulation"},
    ):
        assert code(flow.command("cancel", expected=423)) == "CLEANUP_OUTPUT_FAILED"
    assert flow.get()["phase"] == "awaitingCleanup"
    assert flow.get()["execution"]["cursor"] is None
    flow.command("requestCleanup")
    flow.clean()
    flow.command("submitResult")
