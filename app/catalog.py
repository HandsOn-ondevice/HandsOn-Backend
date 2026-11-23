from copy import deepcopy

from app.models import CURRENT_KIT_VERSION, ExecutionPolicy

POLICY = ExecutionPolicy(
    conditions=[{"id": "placement-20cm", "label": "거리 배치 확인", "repetitions": 3}],
    distanceMinCm=15.0,
    distanceMaxCm=25.0,
    lightMinRaw=1500,
    settlingSeconds=0.2,
).model_dump()
LEGACY_POLICY = {**deepcopy(POLICY), "staleAfterMs": 5000}

PREPARATION = [
    {
        "id": identifier,
        "title": title,
        "description": description,
        "guidance": description,
        "owner": "operator",
        "verifiedAt": "S04",
        "requiredForDeviceCheck": True,
    }
    for identifier, title, description in [
        ("materials", "지급 부품 확인", "LED·저항·초음파센서·연결선을 확인하세요."),
        ("device", "실험 대상 확인", "오렌지파이와 키트 회로를 확인하세요."),
        ("powerOff", "전원 차단 확인", "배선 전 전원을 차단했는지 확인하세요."),
        ("wiring", "배선 확인", "모델별 핀맵과 입력 전압 보호를 확인하세요."),
        ("distance", "대상 배치 확인", "측정 대상을 센서 정면에 배치하세요."),
    ]
] + [
    {
        "id": "communication",
        "title": "장치 응답 확인",
        "description": "서버 장치 점검 결과",
        "guidance": "장치 점검을 실행하세요.",
        "owner": "system",
        "verifiedAt": "S05",
        "requiredForDeviceCheck": False,
    }
]

DEVICE_CHECK = {
    "deviceId": "orange-pi-01",
    "title": "오렌지파이 키트 점검",
    "sensors": [
        {
            "sensorId": "distance-01",
            "title": "초음파 거리 센서",
            "description": "모의 거리값",
            "required": True,
            "metrics": [{"id": "distance", "label": "거리", "unit": "cm"}],
        }
    ],
}


def procedure(
    identifier="kit-distance",
    version=CURRENT_KIT_VERSION,
    title="키트 거리 확인 절차",
    policy=None,
    profile_version=CURRENT_KIT_VERSION,
):
    policy = deepcopy(policy or POLICY)
    return {
        "procedureId": identifier,
        "id": identifier,
        "version": version,
        "approvedVersion": version,
        "approval": "approved",
        "status": "approved",
        "title": title,
        "description": "지급 키트 기반 거리 확인·반복 기록 시연",
        "deviceId": "kit-circuit-01",
        "gatewayId": "orange-pi-01",
        "environmentId": "kit-lab",
        "workProfileId": "kit-distance-v1",
        "preparation": deepcopy(PREPARATION),
        "deviceCheck": deepcopy(DEVICE_CHECK),
        "execution": {**policy, "provenance": "approved", "profileVersion": profile_version},
        "dataOrigin": "simulation",
        "approvedBy": "seed-expert",
        "approvedAt": "2026-11-16T00:00:00Z",
        "code": identifier,
        "estimatedMinutes": 5,
        "stepCount": 6,
        "category": "sensor",
        "equipment": ["오렌지파이", "초음파센서", "LED", "저항", "빵보드"],
        "criteria": [
            {
                "title": "모의 시험 기준",
                "description": f"{policy['distanceMinCm']:g}~{policy['distanceMaxCm']:g}cm, "
                f"총 {sum(c['repetitions'] for c in policy['conditions'])}회",
            }
        ],
        "steps": ["준비물 확인", "배선·대상 배치", "장치 점검", "측정", "완료 확인", "종료"],
        "precautions": ["모든 센서값은 모의값이며 실장비 배선·안전 기준으로 사용할 수 없습니다."],
        "conditions": [
            {"label": c["label"], "repetitions": c["repetitions"]} for c in policy["conditions"]
        ],
    }


PROFILE = {
    "id": "kit-distance-v1",
    "profileVersion": CURRENT_KIT_VERSION,
    "environmentId": "kit-lab",
    "name": "지급 키트 실습실",
    "workType": "거리 확인",
    "deviceName": "Orange Pi 5 Plus",
    "gatewayId": "orange-pi-01",
    "targetDeviceId": "kit-circuit-01",
    "sensorIds": ["distance-01", "light-01"],
    "dataOrigin": "simulation",
    "policy": POLICY,
    "policyStatus": "development-only-not-calibrated",
}
