import json
import threading
import time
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
    delay = 0.0

    def log_message(self, *_args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        Stt.received.append((self.headers.get("Authorization"), self.headers["Content-Type"], body))
        time.sleep(Stt.delay)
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
    Stt.status, Stt.reply, Stt.received, Stt.delay = 200, HEARD, [], 0.0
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


@pytest.mark.parametrize(
    "reply",
    [
        {**HEARD, "text": None},
        {**HEARD, "text": ""},
        {**HEARD, "text": "   "},
        {**HEARD, "text": 3},
        {**HEARD, "segments": "구간"},
        {**HEARD, "segments": ["구간"]},
        {**HEARD, "durationSec": "4초"},
        {**HEARD, "durationSec": True},
        {**HEARD, "model": 1},
        ["not", "an", "object"],
    ],
)
def test_malformed_stt_reply_is_503_and_not_stored(stt_client, reply):
    recording = upload(stt_client)
    Stt.reply = reply
    broken = transcribe(stt_client, recording, "stt-malformed")
    assert broken.status_code == 503, broken.text
    assert broken.json()["error"]["code"] == "STT_UNAVAILABLE"
    Stt.reply = HEARD
    fixed = transcribe(stt_client, recording, "stt-malformed")
    assert fixed.status_code == 201 and fixed.json()["text"] == HEARD["text"]


def test_same_request_at_the_same_time_runs_stt_once(stt_client):
    recording = upload(stt_client)
    Stt.delay = 0.5
    results = []

    def send():
        results.append(transcribe(stt_client, recording, "stt-concurrent"))

    threads = [threading.Thread(target=send) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert len(results) == 3
    assert {r.status_code for r in results} == {201}
    assert len({r.json()["id"] for r in results}) == 1
    assert len(Stt.received) == 1


def test_different_requests_at_the_same_time_each_run_stt(stt_client):
    recording = upload(stt_client)
    Stt.delay = 0.3
    results = []
    threads = [
        threading.Thread(
            target=lambda i=i: results.append(transcribe(stt_client, recording, f"stt-own-{i}"))
        )
        for i in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert {r.status_code for r in results} == {201}
    assert len(Stt.received) == 2


@pytest.mark.parametrize(
    "reply",
    [{"error": "unavailable"}, {"error": ["NO_SPEECH"]}, {"error": {"code": 422}}, ["x"]],
)
def test_malformed_stt_error_body_is_503_not_500(stt_client, reply):
    recording = upload(stt_client)
    Stt.status, Stt.reply = 422, reply
    response = transcribe(stt_client, recording, "stt-bad-error")
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "STT_UNAVAILABLE"
