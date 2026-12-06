from copy import deepcopy

import pytest

from app.catalog import POLICY
from app.draft_content import extract
from app.transcript_policy import apply_explicit_repetitions, explicit_repetitions
from tests.conftest import EX, OP, Flow


@pytest.mark.parametrize(
    "text", ["측정은 1회 진행합니다", "한 번 측정합니다", "총 1회입니다", "1회 진행합니다"]
)
def test_explicit_single_measurement_is_not_replaced_by_three(text):
    assert explicit_repetitions(text) == 1
    result = apply_explicit_repetitions({"execution": deepcopy(POLICY), "pendingItems": []}, text)
    assert result["execution"]["conditions"][0]["repetitions"] == 1


def test_unknown_or_conflicting_counts_are_not_guessed():
    assert explicit_repetitions("준비물은 센서 1개입니다") is None
    assert explicit_repetitions("측정은 2회 진행하고 총 3회 반복합니다") is None


def test_spoken_materials_split_only_when_all_names_are_recognised():
    items, ambiguous = extract(
        "준비물은 오렌지파이 초음파 센서 조도 센서 LED 브레드보드 점퍼선 전원 장치입니다",
        "materials",
    )
    assert len(items) == 7 and ambiguous is False
    items, ambiguous = extract("준비물은 오렌지파이 알수없는부품 LED입니다", "materials")
    assert len(items) == 1 and ambiguous is True


def test_rejected_start_shows_fresh_readings_and_allows_recheck(flow, client, monkeypatch):
    flow.prepare()
    flow.command("startDeviceCheck")
    flow.wait()
    device = client.app.state.service.device
    original = device.read
    monkeypatch.setattr(
        device,
        "read",
        lambda config, clock, sequence: original({**config, "distanceCm": 42.0}, clock, sequence),
    )
    response = flow.command("startExecution", expected=423).json()
    assert "42cm" in response["error"]["message"]
    assert "15~25cm" in response["error"]["message"]
    session = response["session"]
    assert session["phase"] == "awaitingDeviceCheck"
    assert session["deviceChecks"][-1]["status"] == "failed"
    assert session["deviceChecks"][-1]["report"]["sensors"][0]["readings"][0]["value"] == 42.0
    monkeypatch.setattr(device, "read", original)
    flow.command("startDeviceCheck")
    flow.wait()
    assert flow.command("startExecution").json()["phase"] == "running"


def reviewed_procedure(client):
    draft = client.post(
        "/api/v1/procedures/drafts",
        headers=EX,
        json={
            "requestId": "create-real",
            "title": "원래 제목",
            "confirmedText": "센서 연결 후 거리 측정",
            "materials": ["초음파 거리 센서", "조도 센서"],
            "generationMode": "rules",
        },
    ).json()
    steps = [
        {
            "id": "connect",
            "title": "연결 확인",
            "description": "장치 연결을 확인합니다",
            "needsReview": False,
        },
        {
            "id": "distance",
            "title": "거리 측정",
            "description": "거리와 조도를 측정합니다",
            "needsReview": False,
        },
        {
            "id": "finish",
            "title": "작업 종료 확인",
            "description": "실측 기록을 확인합니다",
            "needsReview": False,
        },
    ]
    policy = {
        **deepcopy(POLICY),
        "conditions": [{"id": "one", "label": "1회 검증", "repetitions": 1}],
    }
    draft = client.patch(
        f"/api/v1/procedures/{draft['id']}/draft",
        headers=EX,
        json={
            "requestId": "edit-real",
            "expectedRevision": 0,
            "title": "실제 시연 제목",
            "steps": steps,
            "execution": policy,
            "pendingItems": [],
        },
    ).json()
    response = client.post(
        f"/api/v1/procedures/{draft['id']}/approve",
        headers=EX,
        json={
            "requestId": "approve-real",
            "expectedRevision": draft["revision"],
            "reason": "실제 시연 검토",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_real_procedure_order_measurement_cleanup_and_submission(client):
    p = reviewed_procedure(client)
    assert p["title"] == "실제 시연 제목"
    assert "조도 센서" in p["preparation"][0]["description"]
    assert len(p["deviceCheck"]["sensors"]) == 2
    response = client.post(
        "/api/v1/sessions",
        headers=OP,
        json={
            "requestId": "start-real",
            "procedureId": p["procedureId"],
            "procedureVersion": p["version"],
            "workflowVersion": "2.0",
            "followProcedureSteps": True,
        },
    )
    assert response.status_code == 201, response.text
    flow = object.__new__(Flow)
    flow.client, flow.id = client, response.json()["sessionId"]
    flow.start()
    cursor = flow.get()["execution"]["cursor"]["cursorId"]
    flow.command("confirmProcedureStep", stepId="distance", cursorId=cursor, expected=409)
    flow.command("confirmProcedureStep", stepId="connect", cursorId=cursor)
    flow.command("confirmProcedureStep", stepId="distance", cursorId=cursor, expected=409)
    flow.sample()
    flow.complete(expected=422)
    flow.command("confirmProcedureStep", stepId="distance", cursorId=cursor)
    flow.command("confirmProcedureStep", stepId="finish", cursorId=cursor)
    flow.complete()
    assert flow.get()["phase"] == "awaitingCleanup"
    for check in ("powerOff", "cables", "storage"):
        flow.command("setCleanupCheck", checkId=check, checked=True)
    flow.command("submitResult")
    assert flow.get()["phase"] == "completed"
    assert len([e for e in flow.get()["evidence"] if e["action"] == "procedureStepConfirmed"]) == 3


def test_legacy_client_keeps_measurement_contract(client):
    p = reviewed_procedure(client)
    response = client.post(
        "/api/v1/sessions",
        headers=OP,
        json={
            "requestId": "legacy-session",
            "procedureId": p["procedureId"],
            "procedureVersion": p["version"],
        },
    )
    assert "procedureSteps" not in response.json()["procedure"]["execution"]
