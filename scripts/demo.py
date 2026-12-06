"""Run the normal -> sensor timeout -> recovery -> three confirmations flow over HTTP."""

import argparse
import json
import os
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4


def key():
    return str(uuid4())


def run(base):
    tokens = {
        "operator": os.getenv("HANDSON_OPERATOR_TOKEN", "demo-operator-token"),
        "expert": os.getenv("HANDSON_EXPERT_TOKEN", "demo-expert-token"),
    }

    def call(method, path, payload=None, role="operator"):
        body = json.dumps(payload).encode() if payload is not None else None
        req = Request(
            base.rstrip("/") + path,
            body,
            method=method,
            headers={
                "Authorization": "Bearer " + tokens[role],
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(req, timeout=10) as response:
                return json.load(response)
        except HTTPError as exc:
            raise RuntimeError(f"{method} {path}: {exc.code} {exc.read().decode()}") from exc

    def configure(scenario):
        return call(
            "POST",
            "/api/v1/simulation",
            {
                "requestId": key(),
                "config": {"scenario": scenario},
            },
            "expert",
        )

    health = call("GET", "/api/v1/system/health")
    if health["executionMode"] != "simulation":
        raise RuntimeError("This demo only runs against simulation mode")
    configure("normal")
    session = call("POST", "/api/v1/sessions", {"requestId": key()})
    identifier = session["sessionId"]
    path = f"/api/v1/sessions/{identifier}"

    def get():
        return call("GET", path)

    def command(kind, **values):
        s = get()
        return call(
            "POST",
            path + "/commands",
            {
                "requestId": key(),
                "expectedRevision": s["revision"],
                "command": {"type": kind, **values},
            },
        )

    def settle():
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            call("POST", path + "/heartbeat")
            s = get()
            if not s["pendingJob"]:
                return s
            time.sleep(0.03)
        raise RuntimeError("Job timed out")

    for check in ["materials", "device", "powerOff", "wiring", "distance"]:
        command("setPreparationCheck", checkId=check, checked=True)
    command("completePreparation")
    command("startDeviceCheck")
    assert settle()["phase"] == "readyToExecute"
    command("startExecution")
    cursor = get()["execution"]["cursor"]["cursorId"]
    command("requestExecutionSample", cursorId=cursor)
    old = settle()["execution"]["attempts"][-1]
    configure("timeout")
    assert get()["phase"] == "held"
    configure("normal")
    command("requestRecovery", cursorId=cursor, blockedAttemptId=old["attemptId"])
    recovery = settle()["execution"]["recoveries"][-1]
    assert recovery["status"] == "recovered"
    command("requestRecoveryRemeasurement", cursorId=cursor, recoveryId=recovery["recoveryId"])
    sample = settle()["execution"]["attempts"][-1]
    command("completeExecutionStep", cursorId=cursor, sampleAttemptId=sample["attemptId"])
    for _ in range(2):
        cursor = get()["execution"]["cursor"]["cursorId"]
        command("requestExecutionSample", cursorId=cursor)
        sample = settle()["execution"]["attempts"][-1]
        command("completeExecutionStep", cursorId=cursor, sampleAttemptId=sample["attemptId"])
    result = call("GET", f"/api/v1/results/{identifier}")
    assert result["completedCycles"] == 3
    print(
        json.dumps(
            {
                "sessionId": identifier,
                "phase": result["session"]["phase"],
                "completedCycles": result["completedCycles"],
                "dataOrigin": result["dataOrigin"],
                "recovery": recovery["status"],
                "historyEvents": len(result["session"]["events"]),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    run(parser.parse_args().url)
