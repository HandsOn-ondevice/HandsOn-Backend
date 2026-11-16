import time
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import uuid4


def uid(prefix):
    return f"{prefix}-{uuid4().hex}"


class Clock:
    def __init__(self):
        self.boot_id = uid("boot")

    def now(self):
        return datetime.now(UTC)

    def monotonic(self):
        return time.monotonic()

    def iso(self):
        return self.now().isoformat(timespec="microseconds").replace("+00:00", "Z")


class Device(Protocol):
    origin: str

    def read(self, config: dict, clock: Clock, sequence: int) -> dict: ...

    def set_led(self, state: bool, config: dict) -> dict: ...


class SimulatedDevice:
    origin = "simulation"

    def read(self, config, clock, sequence):
        scenario = config["scenario"]
        value, unit = config["distanceCm"], "cm"
        status, code = "passed", None
        observed = clock.now()
        if scenario in {"disconnected", "timeout", "error"}:
            status = scenario
            code = f"SENSOR_{scenario.upper()}"
            value = None
        elif scenario in {"stale", "frozen"}:
            observed -= timedelta(minutes=5)
            status, code = "stale", "SENSOR_STALE"
        elif scenario == "outOfRange":
            value = 999.0
        elif scenario == "invalidUnit":
            unit = "m"
        elif scenario == "nullValue":
            value = None
        elif scenario == "futureTimestamp":
            observed += timedelta(minutes=1)
        observed_at = observed.isoformat(timespec="microseconds").replace("+00:00", "Z")
        reading = {
            "metricId": "distance",
            "value": value,
            "unit": unit,
            "observedAt": observed_at,
            "source": "api",
            "dataOrigin": self.origin,
            "sampleSequence": sequence,
            "bootId": clock.boot_id,
        }
        sensor = {
            "sensorId": "distance-01",
            "status": status,
            "checkedAt": clock.iso(),
            "readings": [reading],
        }
        if code:
            sensor["issue"] = {"code": code, "message": f"모의 센서 상태: {scenario}"}
        return {
            "deviceId": "orange-pi-01",
            "source": "api",
            "dataOrigin": self.origin,
            "connection": "disconnected" if scenario == "disconnected" else "connected",
            "checkedAt": clock.iso(),
            "sensors": [sensor],
        }

    def set_led(self, state, config):
        if config["ledFailure"]:
            return {"success": False, "state": "unknown", "dataOrigin": self.origin}
        return {"success": True, "state": "on" if state else "off", "dataOrigin": self.origin}


class SimulatedIntents:
    """Conservative fixture adapter, never advertised as STT or an LLM."""

    name = "simulation-rules-v1"

    def interpret(self, text):
        normalized = " ".join(text.strip().split()).rstrip(".!?")
        actions = {
            "현재 거리 알려줘": "readSensor",
            "센서값 알려줘": "readSensor",
            "안내 다시 해줘": "repeatGuidance",
            "일시정지": "pause",
            "재개": "resume",
            "작업 취소": "cancel",
            "측정해줘": "requestExecutionSample",
            "완료했어": "completeExecutionStep",
            "다시 측정해줘": "remeasure",
        }
        action = actions.get(normalized)
        return {
            "dataOrigin": "simulation",
            "modelVersion": self.name,
            "text": text,
            "intent": action or "clarification",
            "requiresConfirmation": True,
            "executed": False,
            "message": "후보 명령입니다. 현재 세션의 정형 명령 API로 확인 후 요청하세요."
            if action
            else "명령이 명확하지 않아 실행하지 않았습니다.",
        }
