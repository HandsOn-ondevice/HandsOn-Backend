"""맥북에서 실제 센서 API와 작업 시작/일시정지를 통해 LED를 확인합니다."""

import argparse
import json
import os
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4


class ApiError(RuntimeError):
    pass


class LedCheck:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.token = os.getenv("HANDSON_OPERATOR_TOKEN", "demo-operator-token")
        self.session_id = None
        self.stop = threading.Event()
        self.thread = None

    def call(self, method, path, payload=None):
        data = None if payload is None else json.dumps(payload).encode()
        req = Request(
            self.base + path,
            data=data,
            method=method,
            headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"},
        )
        try:
            with urlopen(req, timeout=15) as response:
                return json.load(response)
        except HTTPError as exc:
            raise ApiError(f"{method} {path}: HTTP {exc.code}\n{exc.read().decode()}") from exc

    @property
    def path(self):
        return "/api/v1/sessions/" + self.session_id

    def get(self):
        return self.call("GET", self.path)

    def command(self, kind, **values):
        session = self.get()
        return self.call(
            "POST",
            self.path + "/commands",
            {
                "requestId": str(uuid4()),
                "expectedRevision": session["revision"],
                "command": {"type": kind, **values},
            },
        )

    def heartbeat(self):
        while not self.stop.is_set():
            try:
                self.call("POST", self.path + "/heartbeat")
            except Exception as exc:
                print("\n연결 유지 확인 실패. 서버 상태를 확인하세요:", exc, flush=True)
                return
            self.stop.wait(10)

    def wait_check(self):
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            session = self.get()
            if not session.get("pendingJob"):
                return session
            time.sleep(0.5)
        raise RuntimeError("장치 점검이 45초 안에 끝나지 않았습니다.")

    def ensure_state(self, phase, led):
        session = self.get()
        actuator = session.get("actuator", {})
        if (
            session["phase"] != phase
            or actuator.get("success") is not True
            or actuator.get("state") != led
            or actuator.get("dataOrigin") != "hardware"
        ):
            raise RuntimeError(
                "예상한 실제 LED 적용 상태가 아닙니다:\n"
                + json.dumps(
                    {
                        "phase": session["phase"],
                        "actuator": actuator,
                        "holdReason": session.get("holdReason"),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        return session

    def run(self):
        # health의 모드 표기는 해당 팀원 커밋에서 고정값이므로 실측 보고서를 확인합니다.
        sessions = self.call("GET", "/api/v1/sessions")
        active = [s for s in sessions if s["phase"] not in {"completed", "cancelled"}]
        if active:
            raise RuntimeError(
                "기존 진행 중 세션이 있어 새 테스트를 만들지 않았습니다:\n"
                + json.dumps(
                    [{"sessionId": s["sessionId"], "phase": s["phase"]} for s in active],
                    ensure_ascii=False,
                    indent=2,
                )
            )
        procedure = self.call("GET", "/api/v1/procedures/kit-distance?version=1.0.0")
        policy = procedure["execution"]
        low, high = policy["distanceMinCm"], policy["distanceMaxCm"]
        light_min = policy.get("lightMinRaw", 1500)
        print(f"거리 조건: {low}~{high}cm / 밝기 조건: {light_min} ADC 이상", flush=True)
        print("물체를 거리 범위 중앙에 두고 조도 센서를 가리지 마세요.", flush=True)
        print("이 기준은 현재 절차의 개발용 조건이며 센서 정확도·안전 기준은 아닙니다.", flush=True)
        print("재료·장치 준비, 전원을 분리한 상태에서 배선 점검을 마쳤는지 확인하세요.", flush=True)
        if (
            input("준비를 확인했고 API로 LED를 켜고 끄려면 '준비확인'을 입력하세요: ").strip()
            != "준비확인"
        ):
            raise RuntimeError("준비 확인 없이 종료했습니다. 세션은 만들지 않았습니다.")
        report = self.call("GET", "/api/v1/sensors/latest")
        if report.get("dataOrigin") != "hardware" or report.get("connection") != "connected":
            raise RuntimeError(
                "실제 센서 연결을 확인하지 못했습니다. " + json.dumps(report, ensure_ascii=False)
            )
        readings = {}
        for sensor_id in ("distance-01", "light-01"):
            sensor = next((s for s in report["sensors"] if s["sensorId"] == sensor_id), None)
            if not sensor or sensor.get("status") != "passed":
                raise RuntimeError("센서가 정상 상태가 아닙니다: " + str(sensor))
            for reading in sensor["readings"]:
                if reading.get("dataOrigin") != "hardware":
                    raise RuntimeError("모의 측정값이 포함되어 있습니다.")
                readings[reading["metricId"]] = reading
        distance = readings["distance"]
        light = readings["lightRaw"]
        if (
            distance["unit"] != "cm"
            or not low <= distance["value"] <= high
            or light["unit"] != "adc"
            or light["value"] < light_min
        ):
            raise RuntimeError(
                f"조건 불충족: 거리 {distance['value']}cm, 밝기 {light['value']} ADC. "
                "물체와 밝기를 조절한 뒤 다시 실행하세요. 세션은 만들지 않았습니다."
            )
        print(f"실측 확인: {distance['value']}cm / {light['value']} ADC", flush=True)
        session = self.call(
            "POST",
            "/api/v1/sessions",
            {
                "requestId": str(uuid4()),
                "procedureId": "kit-distance",
                "procedureVersion": "1.0.0",
            },
        )
        self.session_id = session["sessionId"]
        print("테스트 세션:", self.session_id, flush=True)
        self.thread = threading.Thread(target=self.heartbeat, daemon=True)
        self.thread.start()
        for check in ("materials", "device", "powerOff", "wiring", "distance"):
            self.command("setPreparationCheck", checkId=check, checked=True)
        self.command("completePreparation")
        self.command("startDeviceCheck")
        checked = self.wait_check()
        if checked["phase"] != "readyToExecute":
            raise RuntimeError(
                "장치 점검 실패:\n"
                + json.dumps(checked.get("deviceChecks"), ensure_ascii=False, indent=2)
            )
        self.command("startExecution")
        self.ensure_state("running", "on")
        print("\nAPI 작업 시작 완료. 실제 LED를 확인하세요.", flush=True)
        if (
            input("LED가 켜졌으면 '켜짐'을 입력하세요. 그 외 입력은 실패로 기록합니다: ").strip()
            != "켜짐"
        ):
            raise RuntimeError("실제 LED 점등을 확인하지 못했습니다.")
        self.ensure_state("running", "on")
        self.command("pause")
        self.ensure_state("held", "off")
        print("\nAPI 일시정지 완료. 실제 LED를 확인하세요.", flush=True)
        if (
            input("LED가 꺼졌으면 '꺼짐'을 입력하세요. 그 외 입력은 실패로 기록합니다: ").strip()
            != "꺼짐"
        ):
            raise RuntimeError("실제 LED 소등을 확인하지 못했습니다.")
        self.ensure_state("held", "off")
        self.command("cancel")
        final = self.ensure_state("cancelled", "off")
        print(
            json.dumps(
                {
                    "sessionId": self.session_id,
                    "phase": final["phase"],
                    "actuatorOrigin": final["actuator"]["dataOrigin"],
                    "apiStartLedOnObserved": True,
                    "apiPauseLedOffObserved": True,
                    "note": "LED 제어 테스트 후 세션을 취소했습니다. 측정 실험 완료를 의미하지 않습니다.",
                },
                ensure_ascii=False,
                indent=2,
            ),
            flush=True,
        )

    def cleanup(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=16)
        if self.session_id:
            try:
                state = self.get()
                if state["phase"] not in {"cancelled", "completed"}:
                    self.command("cancel")
                state = self.get()
                if state.get("actuator", {}).get("state") != "off":
                    raise RuntimeError("LED off 상태를 확인하지 못했습니다.")
                print("테스트 세션 정리 확인:", self.session_id, state["phase"], flush=True)
                return True
            except Exception as exc:
                print("테스트 세션 정리 실패:", self.session_id, exc, flush=True)
                print("서버 터미널에서 Ctrl+C로 종료하고 LED 상태를 확인하세요.", flush=True)
                return False
        return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://192.168.1.2:8080")
    args = parser.parse_args()
    checker = LedCheck(args.url)
    success = False
    try:
        checker.run()
        success = True
    except (Exception, KeyboardInterrupt) as exc:
        print("\n검증 중단:", exc or "사용자가 중단했습니다.", flush=True)
    finally:
        cleaned = checker.cleanup()
    return 0 if success and cleaned else 1


if __name__ == "__main__":
    raise SystemExit(main())
