import time
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.adapters import Clock
from app.config import Settings
from app.main import create_app

OP = {"Authorization": "Bearer demo-operator-token"}
EX = {"Authorization": "Bearer demo-expert-token"}


class AdjustableClock(Clock):
    def __init__(self):
        super().__init__()
        self.offset = 0

    def now(self):
        return super().now() + timedelta(seconds=self.offset)

    def monotonic(self):
        return super().monotonic() + self.offset


class Flow:
    def __init__(self, client, procedure_version=None):
        self.client = client
        payload = {"requestId": self.key()}
        if procedure_version is not None:
            payload["procedureVersion"] = procedure_version
        response = client.post("/api/v1/sessions", headers=OP, json=payload)
        assert response.status_code == 201, response.text
        self.id = response.json()["sessionId"]

    @staticmethod
    def key():
        return str(uuid4())

    def get(self):
        response = self.client.get(f"/api/v1/sessions/{self.id}", headers=OP)
        assert response.status_code == 200, response.text
        return response.json()

    def command(self, kind, expected=200, request_id=None, revision=None, **fields):
        request = {
            "requestId": request_id or self.key(),
            "expectedRevision": self.get()["revision"] if revision is None else revision,
            "command": {"type": kind, **fields},
        }
        response = self.client.post(
            f"/api/v1/sessions/{self.id}/commands", headers=OP, json=request
        )
        assert response.status_code == expected, response.text
        return response

    def wait(self):
        for _ in range(250):
            s = self.get()
            if not s["pendingJob"]:
                return s
            time.sleep(0.01)
        raise AssertionError("Background job did not settle")

    def prepare(self):
        for check in ["materials", "device", "powerOff", "wiring", "distance"]:
            self.command("setPreparationCheck", checkId=check, checked=True)
        self.command("completePreparation")

    def start(self):
        self.prepare()
        response = self.command("startDeviceCheck")
        assert response.json()["deviceChecks"][-1]["status"] == "checking"
        assert self.wait()["phase"] == "readyToExecute"
        self.command("startExecution")

    def sample(self):
        self.command(
            "requestExecutionSample", cursorId=self.get()["execution"]["cursor"]["cursorId"]
        )
        return self.wait()["execution"]["attempts"][-1]

    def complete(self, expected=200):
        a = self.get()["execution"]["attempts"][-1]
        return self.command(
            "completeExecutionStep",
            expected=expected,
            cursorId=a["cursor"]["cursorId"],
            sampleAttemptId=a["attemptId"],
        )

    def scenario(self, scenario="normal", **values):
        response = self.client.post(
            "/api/v1/simulation",
            headers=EX,
            json={"requestId": self.key(), "config": {"scenario": scenario, **values}},
        )
        assert response.status_code == 200, response.text
        return response


@pytest.fixture
def clock():
    return AdjustableClock()


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path, job_delay=0.01, heartbeat_timeout=0)


@pytest.fixture
def client(settings, clock):
    with TestClient(create_app(settings, clock=clock)) as c:
        yield c


@pytest.fixture
def flow(client):
    return Flow(client)
