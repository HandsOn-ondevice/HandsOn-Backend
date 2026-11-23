from app.draft_rules import build_draft, sentences
from tests.conftest import EX

EXPERT_TRANSCRIPT = """“이번 작업은 환경 대응형 센서 노드의 기본 동작 검증입니다.

작업에 필요한 준비물은 Orange Pi 5 Plus, 초음파 거리 센서, 조도 센서, LED, 브레드보드, 점퍼선, 전원 장치입니다.

먼저 Orange Pi와 각 센서가 정상적으로 연결되어 있는지 확인합니다.

그다음 초음파 센서와 대상물 사이의 거리를 확인합니다. 정상 거리 범위는 15cm에서 25cm입니다. 이 범위를 벗어나면 대상물의 위치를 다시 조정한 뒤 재측정합니다.

다음으로 조도 센서값을 확인합니다. 조도 원시값이 1500 이상이면 정상적인 작업 환경으로 판단합니다. 1500보다 낮게 측정되면 주변 환경을 확인하고 다시 측정합니다.

거리와 조도 조건이 모두 정상으로 확인되면 작업을 시작합니다. 작업이 시작되면 LED가 정상적으로 켜지는지 확인합니다.

작업 중 센서값이 기준을 벗어나거나 정상적인 값이 수신되지 않으면 다음 단계로 진행하지 않고 현재 작업을 보류합니다. 문제를 해결한 뒤 센서 상태를 다시 확인하고 정상으로 확인되면 작업을 재개합니다.

모든 조건과 장치 동작을 확인한 뒤 현재 단계를 완료하고 작업을 종료합니다.”"""


def test_expert_transcript_becomes_reviewable_steps_materials_and_criteria():
    draft = build_draft(EXPERT_TRANSCRIPT)
    assert draft["overview"] == "환경 대응형 센서 노드의 기본 동작 검증"
    assert draft["materials"] == [
        "Orange Pi 5 Plus",
        "초음파 거리 센서",
        "조도 센서",
        "LED",
        "브레드보드",
        "점퍼선",
        "전원 장치",
    ]
    assert [s["title"] for s in draft["steps"]] == [
        "장치·센서 연결 확인",
        "초음파 거리 측정",
        "조도 측정",
        "작업 시작",
        "LED 점등 확인",
        "이상 시 작업 보류·재개",
        "단계 완료·작업 종료",
    ]
    assert all(s["needsReview"] for s in draft["steps"])
    assert "15cm에서 25cm" in draft["steps"][1]["description"]
    assert "1500보다 낮게" in draft["steps"][2]["description"]
    assert len(draft["precautions"]) == 2
    execution = draft["execution"]
    assert (execution["distanceMinCm"], execution["distanceMaxCm"]) == (15.0, 25.0)
    assert execution["lightMinRaw"] == 1500
    assert any("거리 15~25cm, 조도 1500 이상" in item for item in draft["pendingItems"])
    assert any("반복 횟수(기본 3회)" in item for item in draft["pendingItems"])


def test_stt_text_without_punctuation_still_splits():
    text = (
        "이번 작업은 LED 출력 점검입니다 준비물은 LED, 저항, 점퍼선입니다 먼저 전원 커넥터를 "
        "분리합니다 그다음 LED를 브레드보드에 꽂습니다 다음으로 거리를 20센티미터에서 "
        "30센티미터 사이로 맞춥니다 마지막으로 전원을 연결하고 LED가 켜지는지 확인합니다"
    )
    draft = build_draft(text)
    assert draft["overview"] == "LED 출력 점검"
    assert draft["materials"] == ["LED", "저항", "점퍼선"]
    assert [s["title"] for s in draft["steps"]][0] == "전원 커넥터 분리"
    assert len(draft["steps"]) == 4
    assert (draft["execution"]["distanceMinCm"], draft["execution"]["distanceMaxCm"]) == (20, 30)


def test_other_wording_numbers_and_actions():
    text = (
        "준비물: 온도 센서, 드라이버\n우선 센서 케이블을 정리해 주세요. 이어서 온도 센서를 "
        "교체합니다. 교체 후 5초 동안 안정화한 뒤 3회 반복 측정합니다. 측정값이 이상하면 "
        "작업을 중단합니다. 끝으로 결과를 기록합니다."
    )
    draft = build_draft(text)
    assert [s["title"] for s in draft["steps"]] == [
        "센서 케이블 정리",
        "온도 센서 교체",
        "안정화 후 반복 측정",
        "이상 시 작업 중단",
        "결과 기록",
    ]
    assert draft["criteriaFound"] == {"repetitions": 3, "settlingSeconds": 5.0}
    assert draft["execution"] is None  # no distance range: the expert must set criteria
    assert "거리·반복·안정화 기준을 지정하세요." in draft["pendingItems"]


def test_never_invents_criteria_or_steps():
    draft = build_draft("센서를 연결합니다. 값을 확인합니다.")
    assert draft["execution"] is None and draft["materials"] == []
    assert len(draft["steps"]) == 2
    assert build_draft("   ")["steps"] == []
    assert sentences("“먼저 연결합니다.” 그다음 확인합니다.") == [
        "먼저 연결합니다.",
        "그다음 확인합니다.",
    ]


def test_draft_api_uses_on_device_rules_and_still_needs_review(client):
    response = client.post(
        "/api/v1/procedures/drafts",
        headers=EX,
        json={"requestId": "draft-rules", "title": "센서 노드", "confirmedText": EXPERT_TRANSCRIPT},
    )
    assert response.status_code == 201, response.text
    draft = response.json()
    assert draft["generator"] == "onDevice-rules-v1"
    assert draft["dataOrigin"] == "onDeviceRules"
    assert len(draft["steps"]) == 7 and len(draft["materials"]) == 7
    assert draft["execution"]["distanceMaxCm"] == 25.0
    assert draft["description"] == EXPERT_TRANSCRIPT
    blocked = client.post(
        f"/api/v1/procedures/{draft['id']}/approve",
        headers=EX,
        json={"requestId": "approve-auto", "expectedRevision": 0, "reason": "자동 초안"},
    )
    assert blocked.status_code == 422
