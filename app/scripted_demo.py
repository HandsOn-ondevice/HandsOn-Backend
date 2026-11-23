"""Explicit presentation fixtures. These are not measured STT/model accuracy results."""

from copy import deepcopy

from app.adapters import SimulatedDevice, SimulatedIntents
from app.catalog import POLICY

NAME = "sensor-node-v1"
TITLE = "환경 대응형 센서 노드 기본 동작 검증 · 시연"
TRANSCRIPT = """[시연용 STT 예시문 · 실제 음성 인식 결과가 아닙니다]
이번 작업은 환경 대응형 센서 노드 기본 동작 검증입니다.
먼저 Orange Pi와 센서 연결 상태 확인하고, 초음파 센서와 대상물 거리를 15cm에서 25cm 사이로 맞춰야 합니다.
그다음 조도 센서값 확인하고, 조도값 1500 이상이면 정상 환경으로 판단합니다.
거리와 조도 조건 모두 정상이면 작업 시작하고 LED 정상적으로 켜지는지 확인합니다.
만약 거리나 조도값 기준 만족하지 못하면 다음 단계 진행하지 않고 장치 배치와 주변 환경 다시 확인한 뒤 재측정합니다.
모든 확인 끝나면 현재 단계 완료하고 작업 종료합니다."""
STEPS = [
    "장치 연결 상태 확인",
    "대상물 거리 확인",
    "주변 조도 확인",
    "작업 시작 및 LED 동작 확인",
    "작업 완료",
]
GUIDANCE = [
    "먼저 Orange Pi와 센서 연결 상태를 확인합니다. 응답이 없으면 연결을 다시 확인합니다.",
    "거리 시연값 16.7cm는 15~25cm 기준을 만족합니다. 범위를 벗어나면 배치를 조정하고 재측정합니다.",
    "조도 시연값 lightRaw 2135는 1500 이상입니다. 기준보다 어두우면 주변 환경을 확인하고 다시 측정합니다.",
    "조건 확인 후 ‘작업 시작해’라고 말하고 앱에서 후보를 확인합니다. 실제 LED 점등 여부를 관찰합니다.",
    "측정을 확보한 뒤 ‘현재 단계 완료했어’라고 말하고 확인합니다. 마지막 회차 완료 시 LED를 끄고 기록을 확인합니다.",
]
MATERIALS = [
    "Orange Pi 5 Plus",
    "초음파 거리 센서",
    "조도 센서",
    "LED",
    "브레드보드",
    "점퍼선",
    "전원 장치",
]


def draft():
    return {
        "title": TITLE,
        "description": TRANSCRIPT,
        "steps": [
            {
                "id": f"demo-step-{i}",
                "title": text,
                "description": GUIDANCE[i - 1],
                "needsReview": True,
            }
            for i, text in enumerate(STEPS, 1)
        ],
        "materials": MATERIALS.copy(),
        "precautions": [
            "시연용 센서값입니다.",
            "기준 미충족 시 보류 후 장치 배치·주변 환경을 확인하고 재측정합니다.",
        ],
        "pendingItems": ["시연용 단계와 실행 기준을 검토하세요."],
        "execution": {
            **deepcopy(POLICY),
            "conditions": [
                {"id": "node-validation", "label": "센서 노드 기본 검증", "repetitions": 1}
            ],
        },
        "dataOrigin": "simulation",
        "generator": "scripted-demo-v1",
        "demoScenario": NAME,
    }


class DemoDevice(SimulatedDevice):
    def __init__(self, actuator=None):
        self.actuator = actuator

    def read(self, config, clock, sequence):
        report = super().read({**config, "scenario": "normal", "distanceCm": 16.7}, clock, sequence)
        report["sensors"][1]["readings"][0]["value"] = 2135
        report["demoScenario"] = NAME
        return report

    def set_led(self, state, config):
        return (
            self.actuator.set_led(state, config)
            if self.actuator
            else super().set_led(state, config)
        )


class DemoStt:
    name = "scripted-demo-stt"
    timeout = 1

    def transcribe(self, content, mime_type):
        return {"text": TRANSCRIPT, "model": "scripted-fixture-not-stt", "dataOrigin": "simulation"}


class DemoIntents(SimulatedIntents):
    def interpret(self, text, session=None):
        normalized = text.strip().rstrip(".。!")
        mapped = {"작업 시작해": "startExecution", "현재 단계 완료했어": "completeExecutionStep"}
        result = super().interpret(text, session)
        result.update(demoScenario=NAME)
        if normalized in mapped:
            result["intent"] = mapped[normalized]
        return result
