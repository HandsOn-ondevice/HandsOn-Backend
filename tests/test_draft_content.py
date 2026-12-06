from copy import deepcopy

import pytest

from app import draft_content
from app.catalog import POLICY
from app.models import DraftCreate, DraftPatch
from tests.conftest import EX, OP

MATERIALS = [
    "Orange Pi 5 Plus",
    "초음파 거리 센서",
    "조도 센서",
    "LED",
    "브레드보드",
    "점퍼선",
    "전원 장치",
]
TEXT = (
    "이번 작업은 환경 대응형 센서 노드의 기본 동작 검증입니다.\n"
    "작업에 필요한 준비물은 " + ", ".join(MATERIALS) + "입니다.\n"
    "먼저 Orange Pi와 각 센서가 정상적으로 연결되어 있는지 확인합니다.\n"
    "정상 거리 범위는 15cm에서 25cm입니다."
)


def create(client, key="draft-content", **extra):
    response = client.post(
        "/api/v1/procedures/drafts",
        headers=EX,
        json={"requestId": key, "title": "센서 노드 검증", "confirmedText": TEXT, **extra},
    )
    assert response.status_code == 201, response.text
    return response.json()


def edit(client, draft, key="edit-content", **extra):
    response = client.patch(
        f"/api/v1/procedures/{draft['id']}/draft",
        headers=EX,
        json={
            "requestId": key,
            "expectedRevision": draft["revision"],
            "steps": [{**draft["steps"][0], "needsReview": False}],
            "pendingItems": [],
            "execution": POLICY,
            **extra,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def approve(client, draft, key):
    response = client.post(
        f"/api/v1/procedures/{draft['id']}/approve",
        headers=EX,
        json={
            "requestId": key,
            "expectedRevision": draft["revision"],
            "reason": "원문과 준비물 검토 완료",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_user_transcript_extracts_seven_materials_without_inventing_precautions(client):
    draft = create(client)
    assert draft["materials"] == MATERIALS
    assert draft["precautions"] == []
    assert draft["confirmedText"] == TEXT
    assert draft["generator"] == "transcript-rules-v1" and draft["dataOrigin"] == "simulation"
    assert draft["contentExtraction"]["requiresReview"] is True
    assert draft["contentExtraction"]["ambiguousMaterials"] is False
    assert draft["steps"][0]["needsReview"] is True
    got = client.get(f"/api/v1/procedures/{draft['id']}/draft", headers=EX).json()
    assert got == draft
    blocked = client.post(
        f"/api/v1/procedures/{draft['id']}/approve",
        headers=EX,
        json={"requestId": "early", "expectedRevision": 0, "reason": "미검토"},
    )
    assert blocked.status_code == 422


def test_unpunctuated_stt_preserves_spelling_and_stops_before_next_instruction(client):
    raw = "준비물은 오렌지파이 5러스 초음파 거리센서 조도센서 에리디 브레드보드 전파선 전원 장치치입니다 먼저 배선을 확인합니다"
    draft = create(client, confirmedText=raw)
    assert draft["materials"] == [
        "오렌지파이 5러스 초음파 거리센서 조도센서 에리디 브레드보드 전파선 전원 장치치"
    ]
    assert draft["contentExtraction"]["ambiguousMaterials"] is True
    assert draft["confirmedText"] == raw


def test_explicit_precaution_extraction_and_caller_supplied_lists(client):
    text = "준비물: LED, 저항\n주의사항: 전원을 분리한 상태에서 배선하세요."
    draft = create(client, confirmedText=text)
    assert draft["materials"] == ["LED", "저항"]
    assert draft["precautions"] == ["전원을 분리한 상태에서 배선하세요"]
    supplied = create(
        client, key="provided", materials=["검토한 LED"], precautions=["검토한 주의사항"]
    )
    assert supplied["materials"] == ["검토한 LED"]
    assert supplied["precautions"] == ["검토한 주의사항"]
    assert supplied["contentExtraction"]["sources"] == {
        "materials": "provided",
        "precautions": "provided",
    }
    empty = create(client, key="explicit-empty", materials=[], precautions=[])
    assert empty["materials"] == []


def test_no_materials_in_text_does_not_fill_from_seed_kit(client):
    draft = create(client, confirmedText="센서를 확인하세요. 정상 범위는 15~25cm입니다.")
    assert draft["materials"] == []
    assert draft["contentExtraction"]["sources"]["materials"] == "not-found"
    assert draft_content.extract("준비물은 없습니다.", "materials")[0] == []


def test_edit_omission_preserves_lists_and_explicit_empty_clears(client):
    draft = create(client, precautions=["원래 주의사항"])
    omitted = edit(client, draft)
    assert omitted["materials"] == MATERIALS and omitted["precautions"] == ["원래 주의사항"]
    changed = edit(
        client, omitted, key="replace", materials=["수정한 센서"], precautions=["수정한 주의"]
    )
    assert changed["materials"] == ["수정한 센서"] and changed["precautions"] == ["수정한 주의"]
    cleared = edit(client, changed, key="clear", materials=[], precautions=[])
    assert cleared["materials"] == [] and cleared["precautions"] == []


def test_approval_copies_reviewed_lists_and_old_version_is_immutable(client):
    draft = edit(client, create(client), materials=MATERIALS, precautions=["전원 차단 후 배선"])
    first = approve(client, draft, "approve-first")
    assert first["materials"] == first["equipment"] == MATERIALS
    assert first["precautions"] == ["전원 차단 후 배선"]
    changed = edit(client, draft, key="new-content", materials=["새 부품"], precautions=[])
    second = approve(client, changed, "approve-second")
    assert second["equipment"] == second["materials"] == ["새 부품"]
    assert second["precautions"] == []
    old = client.get(f"/api/v1/procedures/{draft['id']}?version=1.0.0", headers=OP).json()
    assert old == first
    assert old["equipment"] != second["equipment"]


@pytest.mark.parametrize(
    "fields",
    [
        {"materials": None},
        {"materials": [""]},
        {"materials": ["   "]},
        {"materials": ["x" * 501]},
        {"materials": ["LED"] * 51},
        {"precautions": [1]},
        {"precautions": [""]},
    ],
)
def test_lists_are_validated_before_writing(client, fields):
    response = client.post(
        "/api/v1/procedures/drafts",
        headers=EX,
        json={
            "requestId": "invalid-list",
            "title": "검증",
            "confirmedText": TEXT,
            **fields,
        },
    )
    assert response.status_code == 422
    assert client.get("/api/v1/procedures/drafts", headers=EX).json() == []


def test_legacy_creation_and_patch_replay_keep_original_fingerprints(client):
    svc = client.app.state.service
    draft = create(client)
    old_create = DraftCreate(requestId="old-create", title="이전 초안", confirmedText=TEXT)
    svc.mutate(
        "expert-01",
        "old-create",
        "draft.create",
        old_create.model_dump(exclude={"materials", "precautions", "generationMode"}),
        lambda db: (201, draft),
    )
    replay = client.post(
        "/api/v1/procedures/drafts",
        headers=EX,
        json=old_create.model_dump(exclude={"materials", "precautions", "generationMode"}),
    )
    assert replay.status_code == 201 and replay.headers["X-Idempotent-Replay"] == "true"
    old_patch = DraftPatch(
        requestId="old-patch",
        expectedRevision=0,
        steps=draft["steps"],
        pendingItems=[],
        execution=POLICY,
    )
    payload = old_patch.model_dump(exclude={"title", "materials", "precautions"})
    svc.mutate(
        "expert-01", "old-patch", f"draft.patch:{draft['id']}", payload, lambda db: (200, draft)
    )
    replay = client.patch(f"/api/v1/procedures/{draft['id']}/draft", headers=EX, json=payload)
    assert replay.status_code == 200 and replay.headers["X-Idempotent-Replay"] == "true"


def test_content_edits_keep_role_revision_and_idempotency_checks(client):
    draft = create(client)
    payload = {
        "requestId": "save-list",
        "expectedRevision": 0,
        "steps": draft["steps"],
        "pendingItems": [],
        "execution": POLICY,
        "materials": ["LED"],
    }
    url = f"/api/v1/procedures/{draft['id']}/draft"
    assert client.patch(url, headers=OP, json=payload).status_code == 403
    first = client.patch(url, headers=EX, json=payload)
    assert first.status_code == 200
    replay = client.patch(url, headers=EX, json=payload)
    assert replay.json() == first.json() and replay.headers["X-Idempotent-Replay"] == "true"
    changed = deepcopy(payload)
    changed["materials"] = ["저항"]
    assert client.patch(url, headers=EX, json=changed).json()["error"]["code"] == "REQUEST_CONFLICT"
    changed["requestId"] = "old-revision"
    assert (
        client.patch(url, headers=EX, json=changed).json()["error"]["code"] == "REVISION_CONFLICT"
    )


def test_material_only_patch_repairs_existing_draft_without_inventing_policy(client):
    draft = create(client, confirmedText="인식한 원문", materials=[])
    response = client.patch(
        f"/api/v1/procedures/{draft['id']}/draft",
        headers=EX,
        json={
            "requestId": "materials-only",
            "expectedRevision": 0,
            "materials": MATERIALS,
        },
    )
    assert response.status_code == 200, response.text
    fixed = response.json()
    assert fixed["materials"] == MATERIALS
    assert fixed["steps"] == draft["steps"] and fixed["pendingItems"] == draft["pendingItems"]
    assert fixed["execution"] is None and fixed["confirmedText"] == draft["confirmedText"]
    assert fixed["revision"] == 1


@pytest.mark.parametrize("extra", [{}, {"steps": []}, {"execution": None}, {"materials": None}])
def test_invalid_partial_patch_does_not_change_draft(client, extra):
    draft = create(client)
    response = client.patch(
        f"/api/v1/procedures/{draft['id']}/draft",
        headers=EX,
        json={
            "requestId": "invalid-partial",
            "expectedRevision": 0,
            **extra,
        },
    )
    assert response.status_code == 422
    assert client.get(f"/api/v1/procedures/{draft['id']}/draft", headers=EX).json() == draft
