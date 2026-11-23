import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app.adapters import BoardStt
from app.config import Settings
from app.main import create_app
from tests.conftest import EX
from tests.test_api import wav


class Stt(BaseHTTPRequestHandler):
    """Stub of the board STT service's /v1/stt/transcribe (no model, loopback only)."""

    status = 200
    reply = {}
    received = []

    def log_message(self, *_args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        Stt.received.append((self.headers.get("Authorization"), self.headers["Content-Type"], body))
        data = json.dumps(Stt.reply).encode()
        self.send_response(Stt.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


HEARD = {
    "text": "전원 커넥터를 먼저 분리하고 거리 센서를 연결합니다",
    "segments": [{"startSec": 0.2, "endSec": 3.1, "text": "전원 커넥터를 먼저 분리하고"}],
    "durationSec": 4.0,
    "model": "sense-voice-int8 + silero-vad",
}


@pytest.fixture
def stt():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Stt)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Stt.status, Stt.reply, Stt.received = 200, HEARD, []
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture
def stt_client(tmp_path, clock, stt):
    token = tmp_path / "stt_token.txt"
    token.write_text("stt-token-for-tests\n", encoding="utf-8")
    settings = Settings(
        data_dir=tmp_path,
        job_delay=0.01,
        heartbeat_timeout=0,
        stt_url=stt,
        stt_token_file=str(token),
    )
    with TestClient(create_app(settings, clock=clock)) as client:
        yield client


def upload(client, key="audio-stt"):
    response = client.post(
        "/api/v1/recordings",
        headers={**EX, "Idempotency-Key": key},
        files={"file": ("explain.wav", wav(), "audio/wav")},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def transcribe(client, recording, request_id):
    return client.post(
        "/api/v1/transcriptions",
        headers=EX,
        json={"requestId": request_id, "recordingId": recording},
    )


def test_board_stt_transcribes_stored_recording_without_fixture(stt_client):
    recording = upload(stt_client)
    response = transcribe(stt_client, recording, "stt-1")
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["status"] == "completed"
    assert result["text"] == HEARD["text"]
    assert result["dataOrigin"] == "onDeviceStt"
    assert result["segments"] == HEARD["segments"]
    auth, mime, body = Stt.received[-1]
    assert (auth, mime, body) == ("Bearer stt-token-for-tests", "audio/wav", wav())
    stored = stt_client.get(f"/api/v1/transcriptions/{result['id']}", headers=EX).json()
    assert stored == result


def test_replayed_request_returns_same_transcript_without_second_stt_run(stt_client):
    recording = upload(stt_client)
    first = transcribe(stt_client, recording, "stt-replay").json()
    again = transcribe(stt_client, recording, "stt-replay")
    assert again.json() == first
    assert again.headers["X-Idempotent-Replay"] == "true"
    assert len(Stt.received) == 1


def test_stt_outage_is_retryable_with_same_request_id(stt_client):
    recording = upload(stt_client)
    Stt.status, Stt.reply = 503, {"error": {"code": "STT_BUSY", "message": "busy"}}
    busy = transcribe(stt_client, recording, "stt-retry")
    assert busy.status_code == 503
    assert busy.json()["error"]["code"] == "STT_UNAVAILABLE"
    assert busy.json()["error"]["retryable"] is True
    Stt.status, Stt.reply = 200, HEARD
    retried = transcribe(stt_client, recording, "stt-retry")
    assert retried.status_code == 201 and retried.json()["text"] == HEARD["text"]


def test_rejected_audio_is_a_stored_domain_error(stt_client):
    recording = upload(stt_client)
    Stt.status, Stt.reply = 422, {"error": {"code": "NO_SPEECH", "message": "말소리 없음"}}
    first = transcribe(stt_client, recording, "stt-silent")
    assert first.status_code == 422
    assert first.json()["error"]["code"] == "NO_SPEECH"
    Stt.status, Stt.reply = 200, HEARD
    again = transcribe(stt_client, recording, "stt-silent")
    assert again.status_code == 422 and len(Stt.received) == 1


def test_unknown_recording_is_not_sent_to_stt(stt_client):
    response = transcribe(stt_client, "recording-missing", "stt-missing")
    assert response.status_code == 404
    assert Stt.received == []


def test_board_stt_must_stay_on_this_board():
    with pytest.raises(ValueError):
        BoardStt("http://192.168.1.2:8768", "token")
    with pytest.raises(ValueError):
        BoardStt("http://127.0.0.1:8768", "")


def test_stt_url_needs_token_file(tmp_path, clock):
    settings = Settings(data_dir=tmp_path, stt_url="http://127.0.0.1:8768")
    with pytest.raises(ValueError), TestClient(create_app(settings, clock=clock)):
        pass
