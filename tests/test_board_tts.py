import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app.adapters import BoardTts
from app.config import Settings
from app.main import create_app
from tests.conftest import EX, OP
from tests.test_api import wav

SPOKEN = wav()


class Tts(BaseHTTPRequestHandler):
    """Stub of the board speech service's /v1/tts/synthesize (no model, loopback only)."""

    status = 200
    reply = SPOKEN
    content_type = "audio/wav"
    received = []

    def log_message(self, *_args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Tts.received.append((self.headers.get("Authorization"), body))
        data = Tts.reply if isinstance(Tts.reply, bytes) else json.dumps(Tts.reply).encode()
        self.send_response(Tts.status)
        self.send_header("Content-Type", Tts.content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def tts_client(tmp_path, clock):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Tts)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Tts.status, Tts.reply, Tts.content_type, Tts.received = 200, SPOKEN, "audio/wav", []
    token = tmp_path / "tts_token.txt"
    token.write_text("tts-token-for-tests\n", encoding="utf-8")
    settings = Settings(
        data_dir=tmp_path,
        job_delay=0.01,
        heartbeat_timeout=0,
        tts_url=f"http://127.0.0.1:{server.server_address[1]}",
        tts_token_file=str(token),
    )
    with TestClient(create_app(settings, clock=clock)) as client:
        yield client
    server.shutdown()
    server.server_close()


def say(client, text="측정을 시작합니다.", headers=OP):
    return client.post("/api/v1/speech", headers=headers, json={"text": text})


def test_speech_returns_board_wav_for_either_role(tts_client):
    for headers in (OP, EX):
        response = say(tts_client, headers=headers)
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "audio/wav"
        assert response.content == SPOKEN
    assert Tts.received[-1] == ("Bearer tts-token-for-tests", {"text": "측정을 시작합니다."})
    health = tts_client.get("/api/v1/system/health").json()
    assert health["components"]["tts"] == "onDeviceTts"


def test_speech_needs_text(tts_client):
    assert (
        tts_client.post("/api/v1/speech", headers=OP).json()["error"]["code"] == "INVALID_REQUEST"
    )
    assert say(tts_client, "").status_code == 422
    assert say(tts_client, "가" * 301).status_code == 422
    assert Tts.received == []


def test_rejected_text_keeps_tts_code(tts_client):
    Tts.status, Tts.content_type = 400, "application/json"
    Tts.reply = {"error": {"code": "EMPTY_TEXT", "message": "읽을 문장이 없습니다."}}
    response = say(tts_client, "...")
    assert (response.status_code, response.json()["error"]["code"]) == (400, "EMPTY_TEXT")


@pytest.mark.parametrize(
    "status,content_type,reply",
    [
        (503, "application/json", {"error": {"code": "TTS_BUSY", "message": "busy"}}),
        (500, "application/json", {"error": {"code": "TTS_FAILED", "message": "x"}}),
        (200, "application/json", {"text": "not audio"}),
        (200, "audio/wav", b"not a wav file"),
    ],
)
def test_tts_failure_is_retryable_503(tts_client, status, content_type, reply):
    Tts.status, Tts.content_type, Tts.reply = status, content_type, reply
    response = say(tts_client)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "TTS_UNAVAILABLE"
    assert response.json()["error"]["retryable"] is True


def test_speech_without_board_tts_keeps_subtitle_fallback(client):
    response = client.post("/api/v1/speech", headers=OP, json={"text": "안내"})
    assert (response.status_code, response.json()["error"]["code"]) == (503, "TTS_NOT_CONNECTED")
    assert client.get("/api/v1/system/health").json()["components"]["tts"] == "not_connected"


def test_board_tts_must_stay_on_this_board(tmp_path, clock):
    with pytest.raises(ValueError):
        BoardTts("http://192.168.1.2:8768", "token")
    with pytest.raises(ValueError):
        BoardTts("http://127.0.0.1:8768", "")
    settings = Settings(data_dir=tmp_path, tts_url="http://127.0.0.1:8768")
    with pytest.raises(ValueError), TestClient(create_app(settings, clock=clock)):
        pass


def wav_bytes(frames=160, width=2, rate=16000, declared=None):
    import io
    import wave

    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(b"\x00" * width * frames)
    data = bytearray(out.getvalue())
    if declared is not None:  # claim more audio than the file holds
        data[40:44] = (declared * width).to_bytes(4, "little")
    return bytes(data)


@pytest.mark.parametrize(
    "status,content_type,reply",
    [
        (503, "application/json", {"error": "unavailable"}),
        (400, "application/json", {"error": "unavailable"}),
        (400, "application/json", {"error": ["EMPTY_TEXT"]}),
        (400, "application/json", {"error": {"code": 400, "message": "x"}}),
        (400, "application/json", ["not", "an", "object"]),
        (400, "text/plain", b"not json"),
    ],
)
def test_malformed_tts_error_body_is_503_not_500(tts_client, status, content_type, reply):
    Tts.status, Tts.content_type, Tts.reply = status, content_type, reply
    response = say(tts_client)
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "TTS_UNAVAILABLE"


@pytest.mark.parametrize(
    "audio",
    [
        b"RIFF\x04\x00\x00\x00WAVE",  # 12-byte header only
        wav_bytes(frames=0),  # valid header, no audio
        wav_bytes(frames=160, declared=16000),  # truncated data
        wav_bytes(width=1),  # 8-bit PCM
        wav_bytes(rate=96000),  # outside the board TTS range
    ],
)
def test_broken_wav_is_503_not_200(tts_client, audio):
    Tts.reply = audio
    response = say(tts_client)
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "TTS_UNAVAILABLE"


def test_complete_wav_still_passes(tts_client):
    Tts.reply = wav_bytes(frames=22050, rate=22050)
    response = say(tts_client)
    assert response.status_code == 200 and response.content == Tts.reply
