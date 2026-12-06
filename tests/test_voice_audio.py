import threading
from http.server import ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import EX, OP, Flow
from tests.test_agent_intents import Agent, complete_command, proposal
from tests.test_api import wav
from tests.test_board_stt import HEARD, Stt


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def voice_flow(tmp_path, clock):
    agent, stt = serve(Agent), serve(Stt)
    Agent.received, Agent.status = [], 200
    Agent.reply = proposal("proposal", complete_command)
    Stt.status, Stt.reply, Stt.received = 200, {**HEARD, "text": "엘리디 점등 확인 다 했어."}, []
    token = tmp_path / "token.txt"
    token.write_text("token-for-voice-tests\n", encoding="utf-8")
    settings = Settings(
        data_dir=tmp_path,
        job_delay=0.01,
        heartbeat_timeout=0,
        agent_url=f"http://127.0.0.1:{agent.server_address[1]}",
        agent_token_file=str(token),
        stt_url=f"http://127.0.0.1:{stt.server_address[1]}",
        stt_token_file=str(token),
    )
    with TestClient(create_app(settings, clock=clock)) as client:
        yield Flow(client)
    for server in (agent, stt):
        server.shutdown()
        server.server_close()


def speak(flow, data=None, mime="audio/wav", headers=OP):
    return flow.client.post(
        f"/api/v1/sessions/{flow.id}/voice/audio",
        headers=headers,
        files={"file": ("voice.wav", wav() if data is None else data, mime)},
    )


def test_phone_voice_becomes_confirmable_proposal_without_execution(voice_flow):
    voice_flow.start()
    attempt = voice_flow.sample()
    before = voice_flow.get()

    response = speak(voice_flow)

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["transcript"]["text"] == "엘리디 점등 확인 다 했어."
    assert result["transcript"]["dataOrigin"] == "onDeviceStt"
    assert Agent.received[-1][1]["utterance"] == "엘리디 점등 확인 다 했어."
    assert result["intent"] == "completeExecutionStep"
    assert result["command"] == {
        "type": "completeExecutionStep",
        "cursorId": attempt["cursor"]["cursorId"],
        "sampleAttemptId": attempt["attemptId"],
    }
    assert result["executed"] is False
    assert Stt.received[-1][1] == "audio/wav"
    assert voice_flow.get() == before
    confirm = voice_flow.client.post(
        f"/api/v1/sessions/{voice_flow.id}/commands",
        headers=OP,
        json={
            "requestId": voice_flow.key(),
            "expectedRevision": before["revision"],
            "command": result["command"],
        },
    )
    assert confirm.status_code == 200, confirm.text


def test_phone_voice_errors(voice_flow):
    voice_flow.start()
    assert speak(voice_flow, headers=EX).status_code == 403
    assert speak(voice_flow, mime="text/plain").json()["error"]["code"] == "UNSUPPORTED_AUDIO"
    assert speak(voice_flow, data=b"not a wav").json()["error"]["code"] == "INVALID_AUDIO"
    Stt.status, Stt.reply = 422, {"error": {"code": "NO_SPEECH", "message": "말소리 없음"}}
    silent = speak(voice_flow)
    assert (silent.status_code, silent.json()["error"]["code"]) == (422, "NO_SPEECH")
    Stt.status, Stt.reply = 503, {"error": {"code": "STT_BUSY", "message": "busy"}}
    busy = speak(voice_flow)
    assert (busy.status_code, busy.json()["error"]["code"]) == (503, "STT_UNAVAILABLE")
    Stt.status, Stt.reply = 200, {**HEARD, "text": None}
    broken = speak(voice_flow)
    assert (broken.status_code, broken.json()["error"]["code"]) == (503, "STT_UNAVAILABLE")
    Stt.status, Stt.reply = 200, {**HEARD, "text": "가" * 201}
    assert speak(voice_flow).json()["error"]["code"] == "VOICE_TOO_LONG"


def test_phone_voice_needs_board_stt(flow):
    flow.start()
    response = speak(flow)
    assert (response.status_code, response.json()["error"]["code"]) == (503, "STT_NOT_CONNECTED")


def test_phone_voice_unknown_session_is_not_sent_to_stt(voice_flow):
    voice_flow.id = "session-missing"
    assert speak(voice_flow).status_code == 404
    assert Stt.received == []
