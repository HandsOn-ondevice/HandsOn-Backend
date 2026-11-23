import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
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
            sensor["issue"] = {
                "code": code,
                "message": f"모의 센서 상태: {scenario}",
            }

        light_sensor = {
            "sensorId": "light-01",
            "status": "passed",
            "checkedAt": clock.iso(),
            "readings": [
                {
                    "metricId": "lightRaw",
                    "value": 2400,
                    "unit": "adc",
                    "observedAt": clock.iso(),
                    "source": "api",
                    "dataOrigin": self.origin,
                    "sampleSequence": sequence,
                    "bootId": clock.boot_id,
                }
            ],
        }

        return {
            "deviceId": "orange-pi-01",
            "source": "api",
            "dataOrigin": self.origin,
            "connection": "disconnected" if scenario == "disconnected" else "connected",
            "checkedAt": clock.iso(),
            "sensors": [sensor, light_sensor],
        }

    def set_led(self, state, config):
        if config["ledFailure"]:
            return {
                "success": False,
                "state": "unknown",
                "dataOrigin": self.origin,
            }

        return {
            "success": True,
            "state": "on" if state else "off",
            "dataOrigin": self.origin,
        }


class HardwareDevice:
    origin = "hardware"

    def __init__(self):
        handson_dir = Path(__file__).resolve().parents[2]

        self.ultrasonic_bin = Path("/usr/local/libexec/handson/ultrasonic_once")
        self.ldr_script = handson_dir / "hardware" / "tests" / "ldr_once.py"

    def _read_distance(self):
        result = subprocess.run(
            ["/usr/bin/sudo", "-n", str(self.ultrasonic_bin)],
            capture_output=True,
            text=True,
            timeout=2,
        )

        if result.returncode != 0:
            raise RuntimeError("초음파 센서 측정에 실패했습니다.")

        # wiringOP 내부에서 출력되는 aa, bb 같은 문자열은 무시하고
        # 실제 거리 숫자만 찾는다.
        for line in reversed(result.stdout.splitlines()):
            try:
                value = float(line.strip())

                if 2.0 <= value <= 400.0:
                    return round(value, 1)

            except ValueError:
                continue

        raise RuntimeError("유효한 거리값을 찾지 못했습니다.")

    def _read_light(self):
        result = subprocess.run(
            ["/usr/bin/python3", str(self.ldr_script)],
            capture_output=True,
            text=True,
            timeout=2,
        )

        if result.returncode != 0:
            raise RuntimeError("조도 센서 측정에 실패했습니다.")

        line = result.stdout.strip().splitlines()[-1]
        raw_text, voltage_text = line.split(",", 1)

        raw = int(raw_text)
        voltage = float(voltage_text)

        if not 0 <= raw <= 4095:
            raise RuntimeError("유효한 조도 센서값이 아닙니다.")

        return raw, round(voltage, 3)

    def read(self, config, clock, sequence):
        try:
            value = self._read_distance()

            status = "passed"
            connection = "connected"
            issue = None

        except Exception as exc:
            value = None
            status = "error"
            connection = "error"

            issue = {
                "code": "SENSOR_ERROR",
                "message": str(exc),
            }

        reading = {
            "metricId": "distance",
            "value": value,
            "unit": "cm",
            "observedAt": clock.iso(),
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

        if issue:
            sensor["issue"] = issue

        try:
            light_raw, light_voltage = self._read_light()
            light_sensor = {
                "sensorId": "light-01",
                "status": "passed",
                "checkedAt": clock.iso(),
                "readings": [
                    {
                        "metricId": "lightRaw",
                        "value": light_raw,
                        "unit": "adc",
                        "observedAt": clock.iso(),
                        "source": "api",
                        "dataOrigin": self.origin,
                        "sampleSequence": sequence,
                        "bootId": clock.boot_id,
                    },
                    {
                        "metricId": "voltage",
                        "value": light_voltage,
                        "unit": "V",
                        "observedAt": clock.iso(),
                        "source": "api",
                        "dataOrigin": self.origin,
                        "sampleSequence": sequence,
                        "bootId": clock.boot_id,
                    },
                ],
            }
        except Exception as exc:
            light_sensor = {
                "sensorId": "light-01",
                "status": "error",
                "checkedAt": clock.iso(),
                "readings": [],
                "issue": {
                    "code": "LIGHT_SENSOR_ERROR",
                    "message": str(exc),
                },
            }

        return {
            "deviceId": "orange-pi-01",
            "source": "api",
            "dataOrigin": self.origin,
            "connection": connection,
            "checkedAt": clock.iso(),
            "sensors": [sensor, light_sensor],
        }

    def set_led(self, state, config):
        try:
            subprocess.run(
                ["gpio", "mode", "8", "out"],
                check=True,
                capture_output=True,
                text=True,
            )

            subprocess.run(
                ["gpio", "write", "8", "1" if state else "0"],
                check=True,
                capture_output=True,
                text=True,
            )

            return {
                "success": True,
                "state": "on" if state else "off",
                "dataOrigin": self.origin,
            }

        except Exception as exc:
            return {
                "success": False,
                "state": "unknown",
                "dataOrigin": self.origin,
                "message": str(exc),
            }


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
            "message": (
                "후보 명령입니다. 현재 세션의 정형 명령 API로 확인 후 요청하세요."
                if action
                else "명령이 명확하지 않아 실행하지 않았습니다."
            ),
        }
