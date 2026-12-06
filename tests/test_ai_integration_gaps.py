import json
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app.adapters import AgentIntents, BoardStt, BoardTts, SttUnavailable, checked_stt_reply
from app.config import Settings
from app.draft_generator import BoardDrafts
from app.main import create_app
from tests.conftest import EX
from tests.test_agent_intents import Agent, proposal, voice
from tests.test_agent_intents import agent as agent_fixture
from tests.test_agent_intents import agent_flow as agent_flow_fixture

agent = agent_fixture
agent_flow = agent_flow_fixture


def test_start_proposal_is_preserved_and_never_executed(agent_flow):
    agent_flow.prepare()
    agent_flow.command("startDeviceCheck")
    before = agent_flow.wait()
    Agent.reply = proposal("proposal", {"type": "startExecution"})
    result = voice(agent_flow, "실험 시작해줘")
    assert result["command"] == {"type": "startExecution"}
    assert result["executed"] is False and agent_flow.get() == before


def test_bound_clarification_proposal_builds_server_command(agent_flow):
    agent_flow.start()
    before = agent_flow.get()
    Agent.reply = proposal(
        "clarification",
        lambda s: {
            "type": "requestVoiceClarification",
            "cursorId": s["execution"]["cursor"]["cursorId"],
        },
    )
    result = voice(agent_flow, "그거 다시 해줘")
    assert result["command"] == {
        "type": "requestVoiceClarification",
        "cursorId": before["execution"]["cursor"]["cursorId"],
        "utterance": "그거 다시 해줘",
    }
    assert agent_flow.get() == before


def test_fixture_remeasurement_builds_a_proposal(flow):
    flow.start()
    before = flow.get()
    result = voice(flow, "다시 측정해줘")
    assert result["command"] == {
        "type": "requestExecutionSample",
        "cursorId": before["execution"]["cursor"]["cursorId"],
    }
    assert flow.get() == before


def test_recovery_remeasurement_binds_latest_recovery(flow):
    flow.start()
    attempt = flow.sample()
    flow.scenario("disconnected")
    cursor = flow.get()["execution"]["cursor"]["cursorId"]
    flow.scenario("normal")
    flow.command("requestRecovery", cursorId=cursor, blockedAttemptId=attempt["attemptId"])
    before = flow.wait()
    result = voice(flow, "다시 측정해줘")
    assert result["command"] == {
        "type": "requestRecoveryRemeasurement",
        "cursorId": cursor,
        "recoveryId": before["execution"]["recoveries"][-1]["recoveryId"],
    }
    assert flow.get() == before


@pytest.mark.parametrize("adapter", [AgentIntents, BoardStt, BoardTts, BoardDrafts])
@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8768@other.example",
        "http://127.0.0.1:8768@other.example",
        "http://localhost:8768?x=1",
        "http://localhost:8768#x",
        "http://localhost",
    ],
)
def test_board_url_must_be_actual_loopback(adapter, url):
    with pytest.raises(ValueError):
        adapter(url, "token")


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1, True])
def test_bad_stt_duration_rejected(value):
    with pytest.raises(SttUnavailable):
        checked_stt_reply({"text": "완료", "durationSec": value})


def test_speech_openapi_is_binary_only(client):
    content = client.get("/openapi.json").json()["paths"]["/api/v1/speech"]["post"]["responses"][
        "200"
    ]["content"]
    assert set(content) == {"audio/wav"} and content["audio/wav"]["schema"]["format"] == "binary"


def test_x_m4a_upload_alias_preserves_original_bytes(client):
    content = b"\x00\x00\x00\x18ftypM4A " + b"\x00" * 24
    result = client.post(
        "/api/v1/recordings",
        headers={**EX, "Idempotency-Key": "m4a-alias"},
        files={"file": ("test.m4a", content, "audio/x-m4a")},
    )
    assert result.status_code == 201, result.text
    audio = client.get(f"/api/v1/recordings/{result.json()['id']}/audio", headers=EX)
    assert audio.content == content


GENERATED = {
    "modelCalled": True,
    "modelVersion": "test-generator-v1",
    "steps": [
        {
            "id": "check",
            "title": "부품 확인",
            "description": "부품을 확인하세요.",
            "needsReview": False,
        }
    ],
    "materials": ["LED", "저항"],
    "precautions": ["전원 차단 후 배선"],
    "pendingItems": [],
    "execution": None,
}


class DraftService(BaseHTTPRequestHandler):
    reply = GENERATED
    calls = 0
    auth = None
    barrier = None

    def log_message(self, *args):
        pass

    def do_POST(self):
        DraftService.body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        DraftService.calls += 1
        DraftService.auth = self.headers.get("Authorization")
        if DraftService.barrier:
            DraftService.barrier.wait(5)
        data = json.dumps(DraftService.reply).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def draft_client(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), DraftService)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    DraftService.reply = GENERATED
    DraftService.calls = 0
    DraftService.barrier = None
    token = tmp_path / "token"
    token.write_text("draft-test-token")
    settings = Settings(
        data_dir=tmp_path / "data",
        heartbeat_timeout=0,
        draft_url=f"http://127.0.0.1:{server.server_address[1]}",
        draft_token_file=str(token),
    )
    try:
        with TestClient(create_app(settings)) as client:
            yield client
    finally:
        server.shutdown()
        server.server_close()


def generate(client, key="generate-ai", **fields):
    return client.post(
        "/api/v1/procedures/drafts",
        headers=EX,
        json={
            "requestId": key,
            "title": "생성 검증",
            "confirmedText": "준비물은 LED, 저항입니다.",
            **fields,
        },
    )


def test_dedicated_draft_gateway_preserves_review_and_source(draft_client):
    response = generate(draft_client)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["dataOrigin"] == "onDeviceDraft" and result["generation"]["modelCalled"] is True
    assert result["materials"] == ["LED", "저항"] and result["steps"][0]["needsReview"] is True
    assert result["pendingItems"] and result["execution"] is None
    assert DraftService.auth == "Bearer draft-test-token"
    assert DraftService.body["confirmedText"].startswith("준비물은")
    replay = generate(draft_client)
    assert replay.json() == result and DraftService.calls == 1
    assert (
        draft_client.get("/api/v1/system/health").json()["components"]["draft"] == "onDeviceDraft"
    )


def test_explicit_rules_and_human_supplied_lists_override(draft_client):
    result = generate(draft_client, generationMode="rules").json()
    assert result["generation"]["modelCalled"] is False and DraftService.calls == 0
    result = generate(draft_client, key="manual-override", materials=["검토한 센서"]).json()
    assert result["materials"] == ["검토한 센서"]


@pytest.mark.parametrize(
    "reply",
    [
        {"steps": []},
        {**GENERATED, "modelCalled": False},
        {**GENERATED, "modelCalled": 1},
        {**GENERATED, "steps": []},
        {**GENERATED, "approval": "approved"},
    ],
)
def test_invalid_ai_draft_never_silently_becomes_rules(draft_client, reply):
    DraftService.reply = reply
    response = generate(draft_client, generationMode="ai")
    assert response.status_code == 503 and response.json()["error"]["code"] == "DRAFT_UNAVAILABLE"
    assert draft_client.get("/api/v1/procedures/drafts", headers=EX).json() == []
    DraftService.reply = GENERATED
    assert generate(draft_client, generationMode="ai").status_code == 201


def test_missing_generator_is_explicit_and_rules_are_labelled(client):
    response = generate(client, generationMode="ai")
    assert response.status_code == 503 and response.json()["error"]["code"] == "DRAFT_NOT_CONNECTED"
    assert generate(client).json()["generation"] == {"mode": "rules", "modelCalled": False}


def test_same_ai_draft_requests_call_model_once(draft_client):
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: generate(draft_client), range(2)))
    assert [r.status_code for r in results] == [201, 201]
    assert results[0].json() == results[1].json() and DraftService.calls == 1


def test_board_redirect_never_forwards_authentication():
    from app.adapters import TtsUnavailable

    class Redirect(BaseHTTPRequestHandler):
        hits = 0

        def log_message(self, *args):
            pass

        def do_POST(self):
            self.send_response(302)
            self.send_header("Location", "/leak")
            self.end_headers()

        def do_GET(self):
            Redirect.hits += 1
            self.send_response(200)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        adapter = BoardTts(f"http://127.0.0.1:{server.server_address[1]}", "test-token")
        with pytest.raises(TtsUnavailable):
            adapter.synthesize("안내")
        assert Redirect.hits == 0
    finally:
        server.shutdown()
        server.server_close()


def test_ai_draft_replay_survives_generator_disconnect(draft_client):
    first = generate(draft_client, generationMode="ai")
    assert first.status_code == 201
    draft_client.app.state.service.drafts = None
    replay = generate(draft_client, generationMode="ai")
    assert replay.status_code == 201 and replay.json() == first.json()
    assert replay.headers["X-Idempotent-Replay"] == "true"
