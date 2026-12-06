import io
import json
import subprocess
import time
import urllib.error
import urllib.request
import wave
from datetime import UTC, datetime, timedelta
from math import isfinite
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from app.board_http import endpoint, open_board


def uid(prefix):
    return f"{prefix}-{uuid4().hex}"


class Clock:
    def __init__(self):
        self.boot_id = uid("boot")

    def now(self):
        return datetime.now(UTC)

    def monotonic(self):
        return time.monotonic()

    def iso(self):
        return self.now().isoformat(timespec="microseconds").replace("+00:00", "Z")


class Device(Protocol):
    origin: str

    def read(self, config: dict, clock: Clock, sequence: int) -> dict: ...

    def set_led(self, state: bool, config: dict) -> dict: ...


class SimulatedDevice:
    origin = "simulation"

    def read(self, config, clock, sequence):
        scenario = config["scenario"]
        value, unit = config["distanceCm"], "cm"
        status, code = "passed", None
        observed = clock.now()

        if scenario in {"disconnected", "timeout", "error"}:
            status = scenario
            code = f"SENSOR_{scenario.upper()}"
            value = None

        elif scenario in {"stale", "frozen"}:
            observed -= timedelta(minutes=5)
            status, code = "stale", "SENSOR_STALE"

        elif scenario == "outOfRange":
            value = 999.0

        elif scenario == "invalidUnit":
            unit = "m"

        elif scenario == "nullValue":
            value = None

        elif scenario == "futureTimestamp":
            observed += timedelta(minutes=1)

        observed_at = observed.isoformat(timespec="microseconds").replace("+00:00", "Z")

        reading = {
            "metricId": "distance",
            "value": value,
            "unit": unit,
            "observedAt": observed_at,
            "source": "api",
            "dataOrigin": self.origin,
            "sampleSequence": sequence,
            "bootId": clock.boot_id,
        }

        sensor = {
            "sensorId": "distance-01",
            "status": status,
            "checkedAt": clock.iso(),
            "readings": [reading],
        }

        if code:
            sensor["issue"] = {
                "code": code,
                "message": f"모의 센서 상태: {scenario}",
            }

        light_observed_at = clock.iso()
        light_sensor = {
            "sensorId": "light-01",
            "status": "passed",
            "checkedAt": light_observed_at,
            "readings": [
                {
                    "metricId": "lightRaw",
                    "value": 2400,
                    "unit": "adc",
                    "observedAt": light_observed_at,
                    "source": "api",
                    "dataOrigin": self.origin,
                    "sampleSequence": sequence,
                    "bootId": clock.boot_id,
                }
            ],
        }

        return {
            "deviceId": "orange-pi-01",
            "source": "api",
            "dataOrigin": self.origin,
            "connection": "disconnected" if scenario == "disconnected" else "connected",
            "checkedAt": clock.iso(),
            "sensors": [sensor, light_sensor],
        }

    def set_led(self, state, config):
        if config["ledFailure"]:
            return {
                "success": False,
                "state": "unknown",
                "dataOrigin": self.origin,
            }

        return {
            "success": True,
            "state": "on" if state else "off",
            "dataOrigin": self.origin,
        }


class HardwareDevice:
    origin = "hardware"

    def __init__(self):
        handson_dir = Path(__file__).resolve().parents[2]

        self.ultrasonic_bin = Path("/usr/local/libexec/handson/ultrasonic_once")
        self.ldr_script = handson_dir / "hardware" / "tests" / "ldr_once.py"

    def _read_distance(self):
        result = subprocess.run(
            ["/usr/bin/sudo", "-n", str(self.ultrasonic_bin)],
            capture_output=True,
            text=True,
            timeout=2,
        )

        if result.returncode != 0:
            raise RuntimeError("초음파 센서 측정에 실패했습니다.")

        # wiringOP 내부에서 출력되는 aa, bb 같은 문자열은 무시하고
        # 실제 거리 숫자만 찾는다.
        for line in reversed(result.stdout.splitlines()):
            try:
                value = float(line.strip())

                if 2.0 <= value <= 400.0:
                    return round(value, 1)

            except ValueError:
                continue

        raise RuntimeError("유효한 거리값을 찾지 못했습니다.")

    def _read_light(self):
        result = subprocess.run(
            ["/usr/bin/python3", str(self.ldr_script)],
            capture_output=True,
            text=True,
            timeout=2,
        )

        if result.returncode != 0:
            raise RuntimeError("조도 센서 측정에 실패했습니다.")

        line = result.stdout.strip().splitlines()[-1]
        raw_text, voltage_text = line.split(",", 1)

        raw = int(raw_text)
        voltage = float(voltage_text)

        if not 0 <= raw <= 4095:
            raise RuntimeError("유효한 조도 센서값이 아닙니다.")

        return raw, round(voltage, 3)

    def read(self, config, clock, sequence):
        try:
            value = self._read_distance()

            status = "passed"
            connection = "connected"
            issue = None

        except Exception as exc:
            value = None
            status = "error"
            connection = "error"

            issue = {
                "code": "SENSOR_ERROR",
                "message": str(exc),
            }

        reading = {
            "metricId": "distance",
            "value": value,
            "unit": "cm",
            "observedAt": clock.iso(),
            "source": "api",
            "dataOrigin": self.origin,
            "sampleSequence": sequence,
            "bootId": clock.boot_id,
        }

        sensor = {
            "sensorId": "distance-01",
            "status": status,
            "checkedAt": clock.iso(),
            "readings": [reading],
        }

        if issue:
            sensor["issue"] = issue

        try:
            light_raw, light_voltage = self._read_light()
            light_observed_at = clock.iso()
            light_sensor = {
                "sensorId": "light-01",
                "status": "passed",
                "checkedAt": light_observed_at,
                "readings": [
                    {
                        "metricId": "lightRaw",
                        "value": light_raw,
                        "unit": "adc",
                        "observedAt": light_observed_at,
                        "source": "api",
                        "dataOrigin": self.origin,
                        "sampleSequence": sequence,
                        "bootId": clock.boot_id,
                    },
                    {
                        "metricId": "voltage",
                        "value": light_voltage,
                        "unit": "V",
                        "observedAt": light_observed_at,
                        "source": "api",
                        "dataOrigin": self.origin,
                        "sampleSequence": sequence,
                        "bootId": clock.boot_id,
                    },
                ],
            }
        except Exception as exc:
            light_sensor = {
                "sensorId": "light-01",
                "status": "error",
                "checkedAt": clock.iso(),
                "readings": [],
                "issue": {
                    "code": "LIGHT_SENSOR_ERROR",
                    "message": str(exc),
                },
            }

        return {
            "deviceId": "orange-pi-01",
            "source": "api",
            "dataOrigin": self.origin,
            "connection": connection,
            "checkedAt": clock.iso(),
            "sensors": [sensor, light_sensor],
        }

    def set_led(self, state, config):
        try:
            subprocess.run(
                ["gpio", "mode", "8", "out"],
                check=True,
                capture_output=True,
                text=True,
            )

            subprocess.run(
                ["gpio", "write", "8", "1" if state else "0"],
                check=True,
                capture_output=True,
                text=True,
            )

            return {
                "success": True,
                "state": "on" if state else "off",
                "dataOrigin": self.origin,
            }

        except Exception as exc:
            return {
                "success": False,
                "state": "unknown",
                "dataOrigin": self.origin,
                "message": str(exc),
            }


class SimulatedIntents:
    """Conservative fixture adapter, never advertised as STT or an LLM."""

    name = "simulation-rules-v1"

    def interpret(self, text, session=None):
        normalized = " ".join(text.strip().split()).rstrip(".!?")

        actions = {
            "현재 거리 알려줘": "readSensor",
            "센서값 알려줘": "readSensor",
            "안내 다시 해줘": "repeatGuidance",
            "일시정지": "pause",
            "재개": "resume",
            "작업 취소": "cancel",
            "측정해줘": "requestExecutionSample",
            "완료했어": "completeExecutionStep",
            "다시 측정해줘": "remeasure",
        }

        action = actions.get(normalized)

        return {
            "dataOrigin": "simulation",
            "modelVersion": self.name,
            "text": text,
            "intent": action or "clarification",
            "requiresConfirmation": True,
            "executed": False,
            "message": (
                "후보 명령입니다. 현재 세션의 정형 명령 API로 확인 후 요청하세요."
                if action
                else "명령이 명확하지 않아 실행하지 않았습니다."
            ),
        }


# workflowCommand type -> (the only agent kind allowed to carry it, intent here).
# Any other pairing, e.g. kind "no_op" with completeExecutionStep, drops the command.
AGENT_COMMANDS = {
    "startExecution": ("proposal", "startExecution"),
    "completeExecutionStep": ("proposal", "completeExecutionStep"),
    "requestExecutionSample": ("proposal", "requestExecutionSample"),
    "requestVoiceClarification": ("clarification", "clarification"),
}
AGENT_KINDS = {"proposal", "clarification", "no_op", "blocked", "information", "unsupported"}
AGENT_HOLD_KINDS = {"no_op", "blocked"}
AGENT_SESSION_ACTIONS = {"pause": "pause", "resume": "resume"}
AGENT_INFORMATION = {"repeat": "repeatGuidance"}
# The agent's own message for these says "not in the app contract"; this API has them.
AGENT_SESSION_MESSAGES = {
    "pause": "일시정지를 제안합니다. 앱에서 확인해야 처리됩니다.",
    "resume": "작업 재개를 제안합니다. 앱에서 확인해야 처리됩니다.",
}


def _optional(value, kind, field):
    if value is not None and not isinstance(value, kind):
        raise ValueError(f"agent field {field} has the wrong type")
    return value


def checked_agent_reply(result):
    """Validate the agent reply shape before any field is used; raise ValueError otherwise."""
    if not isinstance(result, dict) or result.get("executionPerformed") is not False:
        raise ValueError("agent reply is not a proposal-only answer")
    if result.get("kind") == "recovery_required":
        raise ValueError("agent model unavailable")
    if result.get("kind") not in AGENT_KINDS:
        raise ValueError("unknown agent kind")
    _optional(result.get("message"), str, "message")
    _optional(result.get("interpretation"), dict, "interpretation")
    _optional(result.get("choices"), list, "choices")
    command = _optional(result.get("workflowCommand"), dict, "workflowCommand")
    if command is not None and not isinstance(command.get("type"), str):
        raise ValueError("agent workflowCommand needs a string type")
    prediction = _optional(result.get("prediction"), dict, "prediction")
    if prediction is not None:
        _optional(prediction.get("type"), str, "prediction.type")
        _optional(prediction.get("function"), str, "prediction.function")
        _optional(prediction.get("arguments"), dict, "prediction.arguments")
        _optional((prediction.get("arguments") or {}).get("action"), str, "arguments.action")
    interpretation = result.get("interpretation") or {}
    _optional(interpretation.get("source"), str, "interpretation.source")
    return result


def agent_intent(result):
    """Map a validated agent reply to this API's voice intent vocabulary.

    The agent's kind decides first: hold answers (no_op, blocked) never become a command,
    and a workflowCommand counts only under the kind that may carry it. Pause/resume, which
    the agent reports as unsupported for the app contract, and read-only information
    requests are taken from its parsed prediction. Anything else is a clarification.
    """
    kind = result["kind"]
    if kind in AGENT_HOLD_KINDS:
        return "clarification"
    command = result.get("workflowCommand")
    if command is not None:
        allowed_kind, intent = AGENT_COMMANDS.get(command["type"], (None, "clarification"))
        return intent if kind == allowed_kind else "clarification"
    prediction = result.get("prediction") or {}
    arguments = prediction.get("arguments") or {}
    if prediction.get("type") != "command":
        return "clarification"
    if result.get("kind") == "unsupported" and prediction.get("function") == "session_control":
        return AGENT_SESSION_ACTIONS.get(arguments.get("action"), "clarification")
    if result.get("kind") == "information":
        if prediction.get("function") == "read_sensor":
            return "readSensor"
        if prediction.get("function") == "step_control":
            return AGENT_INFORMATION.get(arguments.get("action"), "clarification")
    return "clarification"


class AgentIntents:
    """On-device command agent on the same board (HandsOn-AI agent_service).

    Sends the utterance and the current session snapshot to the proposal-only agent
    on 127.0.0.1 and maps its answer to an intent. Nothing is executed here: the voice
    route still builds the command from server state and the client confirms it.
    Any agent failure falls back to the fixture rules so voice never blocks work.
    """

    name = "handson-agent"

    def __init__(self, url, token, fallback=None, timeout=15.0):
        if not token:
            raise ValueError("HANDSON_AGENT_TOKEN_FILE must contain the agent token")
        self.url = endpoint(url, "/v1/agent/interpret")
        self.token = token
        self.fallback = fallback or SimulatedIntents()
        self.timeout = timeout

    def _call(self, text, session):
        body = {
            "requestId": "backend-voice-" + uuid4().hex,
            "expectedRevision": session["revision"],
            "utterance": text,
            "session": session,
        }
        request = urllib.request.Request(
            self.url,
            data=json.dumps(body, ensure_ascii=False, default=str).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.token},
            method="POST",
        )
        with open_board(request, timeout=self.timeout) as response:
            result = checked_agent_reply(json.load(response))
        for key, expected in (
            ("sessionId", session["sessionId"]),
            ("expectedRevision", session["revision"]),
        ):
            if key in result and result[key] != expected:
                raise ValueError("agent reply belongs to another session or revision")
        return result

    def interpret(self, text, session=None):
        if session is None:
            return self._fallback(text, "no_session")
        try:
            return self._answer(text, self._call(text, session), session)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            # Transport, shape and mapping problems all fall back; voice never blocks work.
            return self._fallback(text, type(exc).__name__)

    def _answer(self, text, result, session):
        source = (result.get("interpretation") or {}).get("source") or "unknown"
        intent = agent_intent(result)
        message = result.get("message") or "명령이 명확하지 않아 실행하지 않았습니다."
        if result.get("kind") == "unsupported" and intent in AGENT_SESSION_MESSAGES:
            message = AGENT_SESSION_MESSAGES[intent]
        return {
            "dataOrigin": "onDeviceAgent",
            "modelVersion": f"{self.name}:{source}",
            "text": text,
            "intent": intent,
            "requiresConfirmation": True,
            "executed": False,
            "message": message,
            "speechText": message,
            "agent": {
                "clarificationRequested": (
                    result["kind"] == "clarification"
                    and (result.get("workflowCommand") or {}).get("type")
                    == "requestVoiceClarification"
                    and bool((session.get("execution") or {}).get("cursor"))
                    and (result.get("workflowCommand") or {}).get("cursorId")
                    == session["execution"]["cursor"]["cursorId"]
                ),
                "kind": result.get("kind"),
                "source": source,
                "modelCalled": bool((result.get("interpretation") or {}).get("modelCalled")),
                "choices": result.get("choices") or [],
            },
        }

    def _fallback(self, text, reason):
        result = self.fallback.interpret(text)
        result["agentFallback"] = reason
        return result


def service_error(exc):
    """Return (code, message) from a board service error body, or (None, "") if malformed.

    The body must be {"error": {"code": str, "message": str}}; anything else (a string error,
    a list, invalid JSON) is treated as unknown so callers map it to 503 instead of failing.
    """
    try:
        body = json.load(exc)
    except (ValueError, UnicodeDecodeError, OSError):
        return None, ""
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return None, ""
    code, message = error.get("code"), error.get("message")
    if not isinstance(code, str) or not code.strip():
        return None, ""
    return code, message if isinstance(message, str) else ""


class SttUnavailable(Exception):
    """The board STT service could not answer; the same request may be retried."""


class SttRejected(Exception):
    """The board STT service refused this audio (format, length, no speech)."""

    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class BoardStt:
    """Board speech-to-text service on the same board (HandsOn-AI agent_service/stt_service.py).

    Sends the stored recording bytes to 127.0.0.1 and returns the transcript. The MAUM.AI course
    models (silero VAD + SenseVoice) run there; this API never sees model internals.
    """

    name = "board-sensevoice"

    def __init__(self, url, token, timeout=100.0):
        if not token:
            raise ValueError("HANDSON_STT_TOKEN_FILE must contain the STT token")
        self.url = endpoint(url, "/v1/stt/transcribe")
        self.token = token
        self.timeout = timeout

    def transcribe(self, content, mime_type):
        request = urllib.request.Request(
            self.url,
            data=content,
            headers={"Content-Type": mime_type, "Authorization": "Bearer " + self.token},
            method="POST",
        )
        try:
            with open_board(request, timeout=self.timeout) as response:
                result = json.load(response)
        except urllib.error.HTTPError as exc:
            code, message = service_error(exc)
            if exc.code in {400, 413, 415, 422} and code:
                raise SttRejected(exc.code, code, message) from exc
            raise SttUnavailable(code or f"HTTP {exc.code}") from exc
        except (OSError, ValueError) as exc:
            raise SttUnavailable(type(exc).__name__) from exc
        return checked_stt_reply(result)


def checked_stt_reply(result):
    """Validate the STT reply shape; anything unexpected means the service is unusable (503)."""
    if not isinstance(result, dict):
        raise SttUnavailable("STT reply is not an object")
    text = result.get("text")
    if not isinstance(text, str) or not text.strip():
        raise SttUnavailable("STT reply has no transcript text")
    segments = result.get("segments", [])
    if not isinstance(segments, list) or not all(isinstance(s, dict) for s in segments):
        raise SttUnavailable("STT segments have the wrong type")
    duration = result.get("durationSec")
    if duration is not None and (
        isinstance(duration, bool)
        or not isinstance(duration, int | float)
        or not isfinite(duration)
        or duration < 0
    ):
        raise SttUnavailable("STT durationSec has the wrong type")
    if result.get("model") is not None and not isinstance(result["model"], str):
        raise SttUnavailable("STT model has the wrong type")
    return result


class TtsUnavailable(Exception):
    """The board TTS service could not answer; the same text may be requested again."""


class TtsRejected(Exception):
    """The board TTS service refused this text (empty, too long)."""

    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class BoardTts:
    """Board text-to-speech on the same board (HandsOn-AI agent_service/stt_service.py).

    Sends guidance text to 127.0.0.1 and returns WAV bytes made with the MAUM.AI course
    Korean VITS model, so the app can play spoken guidance on the tablet.
    """

    name = "board-vits-ko"

    def __init__(self, url, token, timeout=30.0):
        if not token:
            raise ValueError("HANDSON_TTS_TOKEN_FILE must contain the TTS token")
        self.url = endpoint(url, "/v1/tts/synthesize")
        self.token = token
        self.timeout = timeout

    def synthesize(self, text):
        request = urllib.request.Request(
            self.url,
            data=json.dumps({"text": text}, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.token},
            method="POST",
        )
        try:
            with open_board(request, timeout=self.timeout) as response:
                audio = response.read()
                kind = response.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            code, message = service_error(exc)
            if exc.code in {400, 413} and code:
                raise TtsRejected(exc.code, code, message) from exc
            raise TtsUnavailable(code or f"HTTP {exc.code}") from exc
        except (OSError, ValueError) as exc:
            raise TtsUnavailable(type(exc).__name__) from exc
        if kind.split(";")[0].strip() != "audio/wav" or not playable_wav(audio):
            raise TtsUnavailable("TTS reply is not playable WAV audio")
        return audio


def playable_wav(audio):
    """True only for a complete PCM WAV with audio frames, not just a RIFF/WAVE header."""
    try:
        with wave.open(io.BytesIO(audio)) as w:
            channels, width, rate, frames = (
                w.getnchannels(),
                w.getsampwidth(),
                w.getframerate(),
                w.getnframes(),
            )
            data = w.readframes(frames)
    except (wave.Error, EOFError, ValueError):
        return False
    return (
        channels in {1, 2}
        and width == 2
        and 8000 <= rate <= 48000
        and frames > 0
        and len(data) == frames * channels * width
    )


class DraftUnavailable(Exception):
    """The board agent could not structure the transcript; the template draft is used instead."""


class BoardDraft:
    """Step and criteria structure from the on-device agent (HandsOn-AI agent_service).

    POST /v1/agent/draft on the same board turns a confirmed transcript into reviewable steps
    and suggested execution criteria. Materials and precautions are not taken from it; they
    stay with draft_content's labelled-list rules.
    """

    def __init__(self, url, token, timeout=10.0):
        if not url.startswith(("http://127.0.0.1:", "http://localhost:")):
            raise ValueError("HANDSON_AGENT_URL must be a loopback http URL on this board")
        if not token:
            raise ValueError("HANDSON_AGENT_TOKEN_FILE must contain the agent token")
        self.url = url.rstrip("/") + "/v1/agent/draft"
        self.token = token
        self.timeout = timeout

    def structure(self, text):
        request = urllib.request.Request(
            self.url,
            data=json.dumps({"text": text}, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.token},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                result = json.load(response)
        except (OSError, ValueError) as exc:
            raise DraftUnavailable(type(exc).__name__) from exc
        return checked_draft_structure(result)


def checked_draft_structure(result):
    """Keep only well-formed steps, pending items and an optional execution dict."""
    if not isinstance(result, dict) or result.get("executionPerformed") is not False:
        raise DraftUnavailable("not a proposal-only draft structure")
    steps = result.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 50:
        raise DraftUnavailable("draft structure needs 1-50 steps")
    clean, ids = [], set()
    for step in steps:
        if not isinstance(step, dict):
            raise DraftUnavailable("step is not an object")
        sid, title, text = step.get("id"), step.get("title"), step.get("description")
        if not (isinstance(sid, str) and sid and isinstance(title, str) and title.strip()):
            raise DraftUnavailable("step needs id and title")
        if not isinstance(text, str) or not text.strip() or sid in ids:
            raise DraftUnavailable("step needs a description and a unique id")
        ids.add(sid)
        clean.append(
            {
                "id": sid[:128],
                "title": title[:120],
                "description": text[:10000],
                "needsReview": True,
            }
        )
    pending = result.get("pendingItems", [])
    if not isinstance(pending, list) or not all(isinstance(x, str) and x for x in pending):
        raise DraftUnavailable("pendingItems must be strings")
    execution = result.get("execution")
    if execution is not None and not isinstance(execution, dict):
        raise DraftUnavailable("execution must be an object or null")
    method = result.get("method")
    return {
        "steps": clean,
        "pendingItems": pending[:40],
        "execution": execution,
        "method": method if isinstance(method, str) else "unknown",
    }
