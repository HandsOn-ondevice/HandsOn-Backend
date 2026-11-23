import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app.adapters import BoardDraft
from app.config import Settings
from app.main import create_app
from tests.conftest import EX

TRANSCRIPT = (
    "준비물은 Orange Pi 5 Plus, 초음파 거리 센서, LED입니다. 먼저 센서 연결을 확인합니다. "
    "그다음 거리를 확인합니다. 정상 거리 범위는 15cm에서 25cm입니다."
)
STRUCTURE = {
    "method": "onDevice-rules-v1",
    "overview": None,
    "steps": [
        {
            "id": "step-1",
            "title": "장치·센서 연결 확인",
            "description": "센서 연결을 확인합니다.",
            "needsReview": True,
        },
        {
            "id": "step-2",
            "title": "거리 측정",
            "description": "거리를 확인합니다. 정상 거리 범위는 15cm에서 25cm입니다.",
            "needsReview": True,
        },
    ],
    "pendingItems": [
        "자동으로 나눈 단계를 검토하세요.",
        "설명에서 찾은 기준값을 확인하세요: 거리 15~25cm.",
    ],
    "execution": {
        "conditions": [{"id": "condition-1", "label": "기본 조건", "repetitions": 3}],
        "distanceMinCm": 15.0,
        "distanceMaxCm": 25.0,
        "lightMinRaw": 1500,
        "settlingSeconds": 0.2,
        "staleAfterMs": 30000,
        "checkValidityMs": 30000,
    },
    "criteriaFound": {"distanceMinCm": 15.0, "distanceMaxCm": 25.0},
    "executionPerformed": False,
}


class Agent(BaseHTTPRequestHandler):
    """Stub of the board agent's /v1/agent/draft (no model, loopback only)."""

    status = 200
    reply = STRUCTURE
    received = []

    def log_message(self, *_args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Agent.received.append((self.path, self.headers.get("Authorization"), body))
        data = json.dumps(Agent.reply).encode()
        self.send_response(Agent.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def agent_client(tmp_path, clock):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Agent)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Agent.status, Agent.reply, Agent.received = 200, STRUCTURE, []
    token = tmp_path / "agent_token.txt"
    token.write_text("agent-token-for-tests\n", encoding="utf-8")
    settings = Settings(
        data_dir=tmp_path,
        job_delay=0.01,
        heartbeat_timeout=0,
        agent_url=f"http://127.0.0.1:{server.server_address[1]}",
        agent_token_file=str(token),
    )
    with TestClient(create_app(settings, clock=clock)) as client:
        yield client
    server.shutdown()
    server.server_close()


def create(client, request_id="draft-agent", text=TRANSCRIPT):
    response = client.post(
        "/api/v1/procedures/drafts",
        headers=EX,
        json={"requestId": request_id, "title": "센서 노드", "confirmedText": text},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_agent_steps_and_criteria_with_backend_materials(agent_client):
    draft = create(agent_client)
    path, auth, body = Agent.received[-1]
    assert (path, auth, body) == (
        "/v1/agent/draft",
        "Bearer agent-token-for-tests",
        {"text": TRANSCRIPT},
    )
    assert [s["title"] for s in draft["steps"]] == ["장치·센서 연결 확인", "거리 측정"]
    assert all(s["needsReview"] for s in draft["steps"])
    assert draft["execution"]["distanceMinCm"] == 15.0
    assert draft["stepExtraction"] == {"method": "onDevice-rules-v1", "source": "onDeviceAgent"}
    # Materials and precautions keep the backend's labelled-list rules.
    assert draft["materials"] == ["Orange Pi 5 Plus", "초음파 거리 센서", "LED"]
    assert draft["contentExtraction"]["method"] == "explicit-transcript-rules-v1"
    assert draft["pendingItems"][-1] == "준비물·주의사항과 원문 인식 오류를 검토하세요."
    assert "거리 15~25cm" in draft["pendingItems"][1]
    assert draft["description"] == TRANSCRIPT
    blocked = agent_client.post(
        f"/api/v1/procedures/{draft['id']}/approve",
        headers=EX,
        json={"requestId": "approve-agent", "expectedRevision": 0, "reason": "자동 초안"},
    )
    assert blocked.status_code == 422


def bad_step(**change):
    return {**STRUCTURE, "steps": [{**STRUCTURE["steps"][0], **change}]}


@pytest.mark.parametrize(
    "status,reply",
    [
        (503, {"error": {"code": "AGENT_BUSY", "message": "busy"}}),
        (200, {**STRUCTURE, "executionPerformed": True}),
        (200, {**STRUCTURE, "steps": []}),
        (200, {**STRUCTURE, "steps": "단계"}),
        (200, bad_step(title="")),
        (200, bad_step(description=3)),
        (200, {**STRUCTURE, "steps": [STRUCTURE["steps"][0], STRUCTURE["steps"][0]]}),
        (200, {**STRUCTURE, "pendingItems": [1]}),
        (200, {**STRUCTURE, "execution": "15~25"}),
        (200, {**STRUCTURE, "execution": {**STRUCTURE["execution"], "distanceMinCm": 30.0}}),
        (200, ["not", "an", "object"]),
    ],
)
def test_bad_or_missing_agent_structure_keeps_review_template(agent_client, status, reply):
    Agent.status, Agent.reply = status, reply
    draft = create(agent_client, request_id=f"draft-bad-{len(Agent.received)}")
    assert [s["id"] for s in draft["steps"]] == ["review-transcript"]
    assert draft["execution"] is None
    assert draft["stepExtraction"]["source"] == "backend"
    assert draft["materials"] == ["Orange Pi 5 Plus", "초음파 거리 센서", "LED"]


def test_agent_needs_review_even_if_it_claims_otherwise(agent_client):
    Agent.reply = bad_step(needsReview=False)
    draft = create(agent_client)
    assert draft["steps"][0]["needsReview"] is True


def test_without_agent_draft_is_unchanged(client):
    draft = client.post(
        "/api/v1/procedures/drafts",
        headers=EX,
        json={"requestId": "draft-plain", "title": "제목", "confirmedText": TRANSCRIPT},
    ).json()
    assert [s["id"] for s in draft["steps"]] == ["review-transcript"]
    assert draft["generator"] == "transcript-rules-v1"
    assert draft["stepExtraction"]["source"] == "backend"


def test_board_draft_must_stay_on_this_board():
    with pytest.raises(ValueError):
        BoardDraft("http://192.168.1.2:8767", "token")
    with pytest.raises(ValueError):
        BoardDraft("http://127.0.0.1:8767", "")
