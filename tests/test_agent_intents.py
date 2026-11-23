import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app.adapters import AgentIntents, agent_intent
from app.config import Settings
from app.main import create_app
from tests.conftest import OP, Flow


class Agent(BaseHTTPRequestHandler):
    """Stub of the on-device agent's /v1/agent/interpret (no model, loopback only)."""

    reply = None
    status = 200
    received = []

    def log_message(self, *_args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Agent.received.append((self.headers.get("Authorization"), body))
        data = json.dumps(Agent.reply(body) if callable(Agent.reply) else Agent.reply).encode()
        self.send_response(Agent.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def proposal(kind, command=None, prediction=None, message="에이전트 안내"):
    return lambda body: {
        "kind": kind,
        "message": message,
        "workflowCommand": command(body["session"]) if callable(command) else command,
        "prediction": prediction,
        "interpretation": {"source": "v2", "modelCalled": True},
        "choices": [],
        "executionPerformed": False,
    }


def complete_command(session):
    attempt = session["execution"]["attempts"][-1]
    return {
        "type": "completeExecutionStep",
        "cursorId": session["execution"]["cursor"]["cursorId"],
        "sampleAttemptId": attempt["attemptId"],
    }


@pytest.fixture
def agent():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Agent)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Agent.received, Agent.status = [], 200
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture
def agent_flow(tmp_path, clock, agent):
    token = tmp_path / "agent_token.txt"
    token.write_text("agent-token-for-tests\n", encoding="utf-8")
    settings = Settings(
        data_dir=tmp_path,
        job_delay=0.01,
        heartbeat_timeout=0,
        agent_url=agent,
        agent_token_file=str(token),
    )
    with TestClient(create_app(settings, clock=clock)) as client:
        yield Flow(client)


def voice(flow, text):
    response = flow.client.post(
        f"/api/v1/sessions/{flow.id}/voice/interpret", headers=OP, json={"text": text}
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_agent_completion_becomes_server_built_command_without_execution(agent_flow):
    agent_flow.start()
    attempt = agent_flow.sample()
    before = agent_flow.get()
    Agent.reply = proposal("proposal", complete_command)

    result = voice(agent_flow, "엘이디 점등 확인 다 했어")

    auth, sent = Agent.received[-1]
    assert auth == "Bearer agent-token-for-tests"
    assert sent["utterance"] == "엘이디 점등 확인 다 했어"
    assert sent["session"]["sessionId"] == agent_flow.id
    assert sent["expectedRevision"] == before["revision"]
    assert result["intent"] == "completeExecutionStep"
    assert result["command"] == {
        "type": "completeExecutionStep",
        "cursorId": attempt["cursor"]["cursorId"],
        "sampleAttemptId": attempt["attemptId"],
    }
    assert result["executed"] is False and result["requiresConfirmation"] is True
    assert result["dataOrigin"] == "onDeviceAgent"
    assert result["speechText"] == "에이전트 안내"
    assert agent_flow.get() == before


def test_agent_no_op_and_clarification_never_carry_a_command(agent_flow):
    agent_flow.start()
    agent_flow.sample()
    for reply in [
        proposal("no_op", None, {"type": "no_op", "function": None, "arguments": {}}),
        proposal(
            "no_op",
            None,
            {"type": "command", "function": "step_control", "arguments": {"action": "complete"}},
        ),
        proposal("clarification", {"type": "requestVoiceClarification", "cursorId": "x"}),
    ]:
        Agent.reply = reply
        result = voice(agent_flow, "완료라고 하지 마")
        assert result["intent"] == "clarification"
        assert result["command"] is None


@pytest.mark.parametrize(
    "kind,command",
    [
        ("no_op", complete_command),
        ("blocked", complete_command),
        ("clarification", complete_command),
        ("information", lambda s: {"type": "requestExecutionSample", "cursorId": "x"}),
        ("proposal", {"type": "requestVoiceClarification", "cursorId": "x"}),
    ],
)
def test_agent_command_counts_only_under_its_kind(agent_flow, kind, command):
    agent_flow.start()
    agent_flow.sample()
    Agent.reply = proposal(kind, command)
    result = voice(agent_flow, "완료 처리하지 마")
    assert result["intent"] == "clarification"
    assert result["command"] is None
    assert "agentFallback" not in result


def bad(field, value):
    def reply(body):
        good = proposal("proposal", complete_command)(body)
        if "." in field:
            outer, inner = field.split(".")
            good[outer] = {**(good[outer] or {}), inner: value}
        else:
            good[field] = value
        return good

    return reply


@pytest.mark.parametrize(
    "reply",
    [
        bad("workflowCommand", "completeExecutionStep"),
        bad("workflowCommand", {"cursorId": "x"}),
        bad("prediction", "command"),
        bad("prediction.arguments", ["complete"]),
        bad("interpretation", ["v2"]),
        bad("choices", "repeatGuidance"),
        bad("message", 3),
        bad("kind", "approved"),
        lambda body: ["not", "an", "object"],
    ],
)
def test_malformed_agent_reply_falls_back_instead_of_failing(agent_flow, reply):
    agent_flow.start()
    agent_flow.sample()
    Agent.reply = reply
    result = voice(agent_flow, "완료했어")
    assert result["agentFallback"] == "ValueError"
    assert result["dataOrigin"] == "simulation"


def test_agent_pause_maps_to_backend_pause(agent_flow):
    agent_flow.start()
    Agent.reply = proposal(
        "unsupported",
        None,
        {"type": "command", "function": "session_control", "arguments": {"action": "pause"}},
    )
    result = voice(agent_flow, "케이블 정리하고 올게 잠깐 멈춰 줘")
    assert result["intent"] == "pause"
    assert result["command"] == {"type": "pause"}
    assert result["speechText"].startswith("일시정지를 제안합니다")


@pytest.mark.parametrize("status,reply", [(503, {"error": "busy"}), (200, {"kind": "proposal"})])
def test_agent_failure_falls_back_to_fixture_rules(agent_flow, status, reply):
    agent_flow.start()
    agent_flow.sample()
    Agent.status, Agent.reply = status, reply
    result = voice(agent_flow, "완료했어")
    assert result["agentFallback"]
    assert result["dataOrigin"] == "simulation"
    assert result["intent"] == "completeExecutionStep"


def test_agent_unreachable_falls_back(tmp_path):
    intents = AgentIntents("http://127.0.0.1:9", "token", timeout=1)
    result = intents.interpret("완료했어", {"revision": 1, "sessionId": "s"})
    assert result["agentFallback"] and result["intent"] == "completeExecutionStep"


def test_agent_url_must_stay_on_this_board():
    with pytest.raises(ValueError):
        AgentIntents("http://192.168.1.2:8767", "token")
    with pytest.raises(ValueError):
        AgentIntents("http://127.0.0.1:8767", "")


def test_agent_needs_token_file(tmp_path, clock):
    settings = Settings(data_dir=tmp_path, agent_url="http://127.0.0.1:8767")
    with pytest.raises(ValueError), TestClient(create_app(settings, clock=clock)):
        pass


def test_without_agent_url_fixture_rules_stay_unchanged(flow):
    flow.start()
    result = voice(flow, "완료했어")
    assert result["dataOrigin"] == "simulation"
    assert "agentFallback" not in result
    assert result["speechText"] == "현재 절차를 확인하고 작업 완료를 명시적으로 요청하세요."


def test_agent_intent_mapping_ignores_withheld_predictions():
    withheld = {
        "kind": "no_op",
        "workflowCommand": None,
        "prediction": {
            "type": "command",
            "function": "session_control",
            "arguments": {"action": "pause"},
        },
    }
    assert agent_intent(withheld) == "clarification"
    info = {
        "kind": "information",
        "workflowCommand": None,
        "prediction": {"type": "command", "function": "read_sensor", "arguments": {}},
    }
    assert agent_intent(info) == "readSensor"
