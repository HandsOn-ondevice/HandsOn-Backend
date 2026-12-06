import asyncio
import csv
import hashlib
import io
import json
import secrets
import sqlite3
from contextlib import asynccontextmanager
from copy import deepcopy
from typing import Annotated

from fastapi import Depends, FastAPI, File, Header, Query, UploadFile, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import TypeAdapter, ValidationError
from starlette.exceptions import HTTPException
from starlette.websockets import WebSocketDisconnect

from app import cleanup
from app.adapters import SttRejected, SttUnavailable, TtsRejected, TtsUnavailable, uid
from app.catalog import PROFILE
from app.config import Settings
from app.errors import DomainError
from app.limits import RequestSizeLimit
from app.models import (
    ApproveRequest,
    CommandRequest,
    ConfigureSimulation,
    CreateSession,
    DraftCreate,
    DraftPatch,
    Id,
    ReviewRequest,
    SimulationTranscript,
    SpeechRequest,
    TranscriptionRequest,
    VoiceRequest,
)
from app.responses import DeviceReport, Procedure, Session
from app.service import Service

# A spoken command is a few seconds of audio; also matches VoiceRequest.text max_length.
VOICE_COMMAND_BYTES = 2 * 1024 * 1024
VOICE_TEXT_LIMIT = 200


def create_app(settings=None, clock=None, device=None):
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        app.state.service = Service(settings, clock=clock, device=device)
        monitor = asyncio.create_task(app.state.service.monitor())
        try:
            yield
        finally:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
            await app.state.service.close()

    app = FastAPI(
        title="HandsOn Edge API",
        version="0.2.0",
        lifespan=lifespan,
        description="오렌지파이 센서·LED·보드 AI 연동 및 버전별 정리·제출 흐름을 지원하는 로컬 API.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_private_network=True,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
        expose_headers=["X-Idempotent-Replay"],
    )
    app.add_middleware(RequestSizeLimit, limit=settings.max_upload_bytes + 65536)

    @app.exception_handler(HTTPException)
    async def http_error(_, exc):
        code = "UPLOAD_TOO_LARGE" if exc.status_code == 413 else "HTTP_ERROR"
        return JSONResponse(
            DomainError(code, str(exc.detail), exc.status_code).body(), status_code=exc.status_code
        )

    @app.exception_handler(DomainError)
    async def domain_error(_, exc):
        return JSONResponse(exc.body(), status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_, exc):
        return JSONResponse(
            {
                "error": {
                    "code": "INVALID_REQUEST",
                    "message": "요청 형식·필수값·단위를 확인하세요.",
                    "retryable": False,
                    "details": {"fields": [list(e["loc"]) for e in exc.errors()]},
                }
            },
            status_code=422,
        )

    @app.exception_handler(sqlite3.Error)
    async def storage_error(_, exc):
        return JSONResponse(
            {
                "error": {
                    "code": "STORAGE_UNAVAILABLE",
                    "message": "기록을 저장하지 못했습니다. 성공으로 처리하지 않았습니다.",
                    "retryable": True,
                    "details": {},
                }
            },
            status_code=503,
        )

    def service():
        return app.state.service

    def identify(token):
        if token and secrets.compare_digest(token, settings.operator_token):
            return "operator-01"
        if token and secrets.compare_digest(token, settings.expert_token):
            return "expert-01"
        raise DomainError("UNAUTHORIZED", "유효한 로컬 Bearer 토큰이 필요합니다.", 401)

    def actor(authorization: Annotated[str | None, Header()] = None):
        if not authorization or not authorization.startswith("Bearer "):
            raise DomainError("UNAUTHORIZED", "Bearer 토큰이 필요합니다.", 401)
        return identify(authorization[7:])

    def expert(identity=Depends(actor)):
        if identity != "expert-01":
            raise DomainError("FORBIDDEN", "숙련자 권한이 필요합니다.", 403)
        return identity

    def operator(identity=Depends(actor)):
        if identity != "operator-01":
            raise DomainError("FORBIDDEN", "작업자 권한이 필요합니다.", 403)
        return identity

    def reply(result):
        status, body, replay = result
        return JSONResponse(
            body, status_code=status, headers={"X-Idempotent-Replay": str(replay).lower()}
        )

    def check_key(request_id, header):
        if header is not None and header != request_id:
            raise DomainError("REQUEST_CONFLICT", "본문 requestId와 Idempotency-Key가 다릅니다.")

    def environment(identifier):
        if identifier != "kit-lab":
            raise DomainError("NOT_FOUND", "알 수 없는 작업 환경입니다.", 404)

    @app.get("/api/v1/system/health", tags=["system"])
    def health(svc=Depends(service)):
        return svc.health()

    @app.get("/api/v1/work-profiles", tags=["catalog"])
    def profiles(_=Depends(actor), svc=Depends(service)):
        return [{**PROFILE, "dataOrigin": svc.device.origin}]

    @app.get("/api/v1/environments", tags=["catalog"])
    def environments(_=Depends(actor), svc=Depends(service)):
        return [
            {
                "id": "kit-lab",
                "name": "지급 키트 실습실",
                "workType": "거리 확인",
                "deviceName": "Orange Pi 5 Plus"
                if svc.settings.mode == "hardware"
                else "Orange Pi (simulation)",
                "dataOrigin": svc.device.origin,
            }
        ]

    @app.get("/api/v1/procedures", tags=["procedures"], response_model=list[Procedure])
    def procedures(environmentId: str = "kit-lab", _=Depends(actor), svc=Depends(service)):
        environment(environmentId)
        return svc.approved_procedures(environmentId)

    @app.get("/api/v1/procedures/drafts", tags=["procedures"])
    def drafts(_=Depends(expert), svc=Depends(service)):
        return svc.list("draft")

    @app.post("/api/v1/procedures/drafts", tags=["procedures"])
    def create_draft(body: DraftCreate, identity=Depends(expert), svc=Depends(service)):
        return reply(svc.draft_create(identity, body))

    @app.get("/api/v1/procedures/{identifier}/draft", tags=["procedures"])
    def get_draft(identifier: str, _=Depends(expert), svc=Depends(service)):
        return svc.get("draft", identifier)

    @app.patch("/api/v1/procedures/{identifier}/draft", tags=["procedures"])
    def patch_draft(
        identifier: str, body: DraftPatch, identity=Depends(expert), svc=Depends(service)
    ):
        return reply(svc.draft_patch(identity, identifier, body))

    @app.post("/api/v1/procedures/{identifier}/approve", tags=["procedures"])
    def approve(
        identifier: str, body: ApproveRequest, identity=Depends(expert), svc=Depends(service)
    ):
        return reply(svc.approve(identity, identifier, body))

    @app.get("/api/v1/procedures/{identifier}", tags=["procedures"], response_model=Procedure)
    def get_procedure(
        identifier: str, version: str | None = None, _=Depends(actor), svc=Depends(service)
    ):
        if version:
            return svc.get("procedure", f"{identifier}@{version}")
        matches = [p for p in procedures(svc=svc) if p["procedureId"] == identifier]
        if not matches:
            raise DomainError("NOT_FOUND", "승인된 절차가 없습니다.", 404)
        return matches[0]

    @app.get("/api/v1/sensors/latest", tags=["devices"], response_model=DeviceReport)
    def sensor_latest(_=Depends(actor), svc=Depends(service)):
        return svc.latest()

    @app.get("/api/v1/devices", tags=["devices"])
    def devices(_=Depends(actor), svc=Depends(service)):
        return {
            "gatewayId": "orange-pi-01",
            "targetDeviceId": "kit-circuit-01",
            "hardwareModel": "Orange Pi 5 Plus" if svc.settings.mode == "hardware" else None,
            "dataOrigin": svc.device.origin,
            "health": svc.health(),
        }

    @app.get("/api/v1/simulation", tags=["simulation"])
    def simulation_get(_=Depends(expert), svc=Depends(service)):
        return {
            **svc.get("system", "simulation"),
            "dataOrigin": "simulation",
            "enabled": svc.settings.mode == "simulation",
        }

    @app.post("/api/v1/simulation", tags=["simulation"])
    def simulation_set(body: ConfigureSimulation, identity=Depends(expert), svc=Depends(service)):
        return reply(svc.configure(identity, body))

    @app.post("/api/v1/sessions", tags=["sessions"], status_code=201, response_model=Session)
    def create_session(
        body: CreateSession,
        identity=Depends(operator),
        svc=Depends(service),
        idempotency_key: Annotated[str | None, Header()] = None,
    ):
        check_key(body.requestId, idempotency_key)
        return reply(svc.create_session(identity, body))

    @app.get("/api/v1/sessions", tags=["sessions"], response_model=list[Session])
    def sessions(identity=Depends(actor), svc=Depends(service)):
        return [
            s
            for s in svc.list("session")
            if (
                identity == "expert-01"
                and (s.get("workflowVersion", "1.0") == "1.0" or cleanup.published(s))
            )
            or s["operatorId"] == identity
        ]

    @app.get("/api/v1/sessions/{identifier}", tags=["sessions"], response_model=Session)
    def get_session(identifier: str, identity=Depends(actor), svc=Depends(service)):
        return svc.session(identifier, identity)

    @app.post("/api/v1/sessions/{identifier}/commands", tags=["sessions"], response_model=Session)
    async def command(
        identifier: str,
        body: CommandRequest,
        identity=Depends(operator),
        svc=Depends(service),
        idempotency_key: Annotated[str | None, Header()] = None,
    ):
        check_key(body.requestId, idempotency_key)
        return reply(await svc.command(identity, identifier, body))

    @app.post("/api/v1/sessions/{identifier}/heartbeat", tags=["sessions"])
    def heartbeat(identifier: str, identity=Depends(operator), svc=Depends(service)):
        return svc.heartbeat(identifier, identity)

    @app.get("/api/v1/sessions/{identifier}/history", tags=["sessions"])
    def history(
        identifier: str,
        after: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=1000)] = 100,
        identity=Depends(actor),
        svc=Depends(service),
    ):
        s = svc.session(identifier, identity)
        return {
            "sessionId": identifier,
            "events": s["events"][after : after + limit],
            "lastEventSequence": len(s["events"]),
            "hasMore": len(s["events"]) > after + limit,
        }

    @app.get("/api/v1/sessions/{identifier}/export", tags=["results"])
    def export(
        identifier: str, format: str = "json", identity=Depends(actor), svc=Depends(service)
    ):
        s = svc.session(identifier, identity)
        svc.authorize_result(s, identity)
        if format == "json":
            return Response(
                json.dumps(s, ensure_ascii=False, allow_nan=False),
                media_type="application/json",
                headers={"Content-Disposition": 'attachment; filename="session.json"'},
            )
        if format != "csv":
            raise DomainError("INVALID_REQUEST", "format은 json 또는 csv입니다.", 400)
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(
            [
                "sessionId",
                "attemptId",
                "conditionId",
                "trialIndex",
                "purpose",
                "status",
                "value",
                "unit",
                "observedAt",
                "confirmedAt",
                "dataOrigin",
                "issueCode",
            ]
        )
        for a in (s.get("execution") or {}).get("attempts", []):
            readings = [
                r
                for sensor in a.get("report", {}).get("diagnostics", {}).get("sensors", [])
                for r in sensor.get("readings", [])
            ] or [{}]
            for r in readings:
                row = [
                    identifier,
                    a["attemptId"],
                    a["cursor"]["conditionId"],
                    a["cursor"]["trialIndex"],
                    a["purpose"],
                    a["status"],
                    r.get("value"),
                    r.get("unit"),
                    r.get("observedAt"),
                    a.get("confirmedAt"),
                    r.get("dataOrigin", s.get("dataOrigin", "simulation")),
                    a.get("issue", {}).get("code"),
                ]
                writer.writerow(
                    [
                        "'" + str(v)
                        if isinstance(v, str) and v.startswith(("=", "+", "-", "@"))
                        else v
                        for v in row
                    ]
                )
        return Response(
            "\ufeff" + out.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="measurements.csv"'},
        )

    @app.get("/api/v1/results/{identifier}", tags=["results"])
    def result(identifier: str, identity=Depends(actor), svc=Depends(service)):
        s = svc.session(identifier, identity)
        svc.authorize_result(s, identity)
        if not cleanup.published(s) and s["phase"] not in cleanup.PHASES:
            raise DomainError("INVALID_STATE", "아직 완료된 결과가 아닙니다.")
        return {
            "id": identifier,
            "session": s,
            "completedCycles": svc.count(s),
            "totalCycles": svc.total(s),
            "dataOrigin": s.get("dataOrigin", "simulation"),
            "publicationStatus": "submitted" if cleanup.published(s) else "preview",
            "resultId": identifier,
            "submittedAt": s.get("submittedAt"),
        }

    @app.post("/api/v1/results/{identifier}/reviews", tags=["results"])
    def review(
        identifier: str, body: ReviewRequest, identity=Depends(expert), svc=Depends(service)
    ):
        return reply(svc.review(identity, identifier, body))

    @app.get("/api/v1/home/student", tags=["home"])
    def student_home(
        environmentId: str = "kit-lab", identity=Depends(operator), svc=Depends(service)
    ):
        environment(environmentId)
        return svc.homes(identity)

    @app.get("/api/v1/home/expert", tags=["home"])
    def expert_home(environmentId: str = "kit-lab", identity=Depends(expert), svc=Depends(service)):
        environment(environmentId)
        return svc.homes(identity)

    @app.post("/api/v1/sessions/{identifier}/voice/interpret", tags=["voice"])
    def voice(
        identifier: str, body: VoiceRequest, identity=Depends(operator), svc=Depends(service)
    ):
        return propose_voice(svc, identifier, svc.session(identifier, identity), body.text)

    def propose_voice(svc, identifier, s, text):
        """Interpret text against session s; returns a proposal, never executes it."""
        interpreted = svc.intents.interpret(text, session=deepcopy(s))
        cursor = (s.get("execution") or {}).get("cursor")
        interpreted.update(
            sessionId=identifier,
            expectedRevision=s["revision"],
            cursor=cursor,
            cursorId=cursor["cursorId"] if cursor else None,
            command=None,
        )
        intent = interpreted["intent"]
        if intent == "startExecution" and s["phase"] == "readyToExecute":
            interpreted["command"] = {"type": intent}
        elif intent in {"pause", "resume", "cancel"}:
            interpreted["command"] = {"type": intent}
            if intent == "resume" and s.get("resumePolicyVersion") == "2.0":
                interpreted["confirmationRequirements"] = s.get("hold")
        elif (
            intent in {"requestExecutionSample", "remeasure"} and cursor and s["phase"] == "running"
        ):
            execution = s["execution"]
            if execution.get("needsRemeasurement"):
                recovery = next(
                    (
                        r
                        for r in reversed(execution["recoveries"])
                        if r["status"] == "recovered"
                        and r["cursor"]["cursorId"] == cursor["cursorId"]
                    ),
                    None,
                )
                if recovery:
                    interpreted["command"] = {
                        "type": "requestRecoveryRemeasurement",
                        "cursorId": cursor["cursorId"],
                        "recoveryId": recovery["recoveryId"],
                    }
            else:
                interpreted["command"] = {
                    "type": "requestExecutionSample",
                    "cursorId": cursor["cursorId"],
                }
        elif (
            intent == "clarification"
            and cursor
            and s["phase"] == "running"
            and not s["execution"].get("pendingVoice")
            and (interpreted.get("agent") or {}).get("clarificationRequested")
        ):
            interpreted["command"] = {
                "type": "requestVoiceClarification",
                "cursorId": cursor["cursorId"],
                "utterance": text,
            }
        elif intent == "completeExecutionStep" and cursor:
            from app.engine import latest_attempt

            steps = s["procedure"]["execution"].get("procedureSteps", [])
            index = s["execution"].get("procedureStepIndex", 0)
            attempt = latest_attempt(s)
            if index < len(steps):
                interpreted["command"] = {
                    "type": "confirmProcedureStep",
                    "cursorId": cursor["cursorId"],
                    "stepId": steps[index]["id"],
                }
                interpreted["intent"] = "confirmProcedureStep"
            elif attempt:
                interpreted["command"] = {
                    "type": intent,
                    "cursorId": cursor["cursorId"],
                    "sampleAttemptId": attempt["attemptId"],
                }
        interpreted.setdefault(
            "speechText", "현재 절차를 확인하고 작업 완료를 명시적으로 요청하세요."
        )
        return interpreted

    @app.post(
        "/api/v1/speech",
        tags=["voice"],
        response_class=Response,
        responses={
            200: {
                "content": {"audio/wav": {"schema": {"type": "string", "format": "binary"}}},
                "description": "Spoken guidance (WAV)",
            }
        },
    )
    def speech(body: SpeechRequest | None = None, _=Depends(actor), svc=Depends(service)):
        """Spoken guidance from the board TTS. The app plays the WAV; nothing is stored."""
        if svc.tts is None:
            raise DomainError(
                "TTS_NOT_CONNECTED", "마음AI TTS·스피커 미연결입니다. 앱 자막을 사용하세요.", 503
            )
        if body is None:
            raise DomainError("INVALID_REQUEST", '{"text": "..."} 본문이 필요합니다.', 400)
        try:
            audio = svc.tts.synthesize(body.text)
        except TtsRejected as exc:
            raise DomainError(
                exc.code, exc.message or "읽을 수 없는 문장입니다.", exc.status
            ) from exc
        except TtsUnavailable as exc:
            raise DomainError(
                "TTS_UNAVAILABLE", "보드 음성 합성을 사용할 수 없습니다. 앱 자막을 사용하세요.", 503
            ) from exc
        return Response(audio, media_type="audio/wav")

    async def read_audio(file, limit=None):
        """Read an uploaded WAV/M4A/WebM file and check its size, MIME type and signature."""
        limit = limit or settings.max_upload_bytes
        allowed = {
            "audio/wav",
            "audio/x-wav",
            "audio/mp4",
            "audio/m4a",
            "audio/x-m4a",
            "audio/webm",
        }
        if file.content_type not in allowed:
            raise DomainError("UNSUPPORTED_AUDIO", "WAV·M4A·WebM 오디오를 사용하세요.", 415)
        chunks, size = [], 0
        try:
            while chunk := await file.read(64 * 1024):
                size += len(chunk)
                if size > limit:
                    raise DomainError(
                        "UPLOAD_TOO_LARGE",
                        f"녹음 크기는 {limit // (1024 * 1024)}MiB 이하여야 합니다.",
                        413,
                    )
                chunks.append(chunk)
        finally:
            await file.close()
        content = b"".join(chunks)
        if not content:
            raise DomainError("EMPTY_RECORDING", "빈 녹음은 저장할 수 없습니다.", 400)
        signature_ok = (
            file.content_type in {"audio/wav", "audio/x-wav"}
            and content[:4] == b"RIFF"
            and content[8:12] == b"WAVE"
            or file.content_type in {"audio/mp4", "audio/m4a", "audio/x-m4a"}
            and content[4:8] == b"ftyp"
            or file.content_type == "audio/webm"
            and content[:4] == b"\x1aE\xdf\xa3"
        )
        if not signature_ok:
            raise DomainError(
                "INVALID_AUDIO", "오디오 파일 서명과 MIME 형식이 일치하지 않습니다.", 415
            )
        return content

    @app.post("/api/v1/sessions/{identifier}/voice/audio", tags=["voice"])
    async def voice_audio(
        identifier: str,
        file: Annotated[UploadFile, File()],
        identity=Depends(operator),
        svc=Depends(service),
    ):
        """Researcher voice command from the phone mic: board STT, then the same proposal as
        voice/interpret. The audio is not stored and nothing is executed."""
        if svc.stt is None:
            raise DomainError("STT_NOT_CONNECTED", "보드 음성 인식이 설정되지 않았습니다.", 503)
        svc.session(identifier, identity)
        content = await read_audio(file, VOICE_COMMAND_BYTES)
        try:
            heard = await asyncio.to_thread(svc.stt.transcribe, content, file.content_type)
        except SttRejected as exc:
            raise DomainError(
                exc.code, exc.message or "변환할 수 없는 녹음입니다.", exc.status
            ) from exc
        except SttUnavailable as exc:
            raise DomainError(
                "STT_UNAVAILABLE",
                "보드 음성 인식을 사용할 수 없습니다. 잠시 뒤 다시 요청하세요.",
                503,
            ) from exc
        text = " ".join(str(heard["text"]).split())
        if svc.settings.demo_scenario:
            phase = svc.session(identifier, identity)["phase"]
            text = (
                "작업 시작해."
                if phase == "readyToExecute"
                else "현재 단계 완료했어."
                if phase == "running"
                else "현재 상태 확인"
            )
        if len(text) > VOICE_TEXT_LIMIT:
            raise DomainError("VOICE_TOO_LONG", "명령은 한 문장으로 짧게 말해 주세요.", 422)
        # Interpret against the session as it is after STT, not before.
        s = svc.session(identifier, identity)
        interpreted = await asyncio.to_thread(propose_voice, svc, identifier, s, text)
        interpreted["transcript"] = {
            "text": text,
            "dataOrigin": "simulation" if svc.settings.demo_scenario else "onDeviceStt",
            "provider": svc.stt.name,
            "durationSec": heard.get("durationSec"),
        }
        return interpreted

    @app.post("/api/v1/recordings", tags=["recordings"])
    async def upload(
        file: Annotated[UploadFile, File()],
        identity=Depends(expert),
        svc=Depends(service),
        idempotency_key: Annotated[str, Header()] = "",
    ):
        try:
            request_id = TypeAdapter(Id).validate_python(idempotency_key)
        except ValidationError as exc:
            raise DomainError(
                "INVALID_REQUEST", "업로드에는 Idempotency-Key가 필요합니다.", 400
            ) from exc
        content = await read_audio(file)
        digest = hashlib.sha256(content).hexdigest()

        def operation(db):
            # SQLite BLOB keeps metadata+bytes atomic and avoids user-controlled filesystem paths.
            db.execute(
                "CREATE TABLE IF NOT EXISTS audio_blobs (id TEXT PRIMARY KEY, content BLOB NOT NULL)"
            )
            identifier = uid("recording")
            metadata = {
                "id": identifier,
                "recordingId": identifier,
                "sizeBytes": len(content),
                "mimeType": file.content_type,
                "sha256": digest,
                "createdAt": svc.clock.iso(),
                "createdBy": identity,
                "originalFileName": (file.filename or "recording")[:200],
            }
            db.execute("INSERT INTO audio_blobs VALUES(?,?)", (identifier, content))
            svc.db.put(db, "recording", identifier, metadata)
            return 201, metadata

        return reply(
            svc.mutate(
                identity,
                request_id,
                "recording.upload",
                {"sha256": digest, "mimeType": file.content_type},
                operation,
            )
        )

    @app.get("/api/v1/recordings/{identifier}", tags=["recordings"])
    def recording(identifier: str, _=Depends(expert), svc=Depends(service)):
        return svc.get("recording", identifier)

    @app.get("/api/v1/recordings/{identifier}/audio", tags=["recordings"])
    def recording_audio(identifier: str, _=Depends(expert), svc=Depends(service)):
        metadata = svc.get("recording", identifier)
        with svc.db.transaction() as db:
            row = db.execute("SELECT content FROM audio_blobs WHERE id=?", (identifier,)).fetchone()
        if not row:
            raise DomainError("NOT_FOUND", "원본 녹음이 없습니다.", 404)
        return Response(row[0], media_type=metadata["mimeType"])

    @app.post("/api/v1/simulation/transcripts", tags=["simulation"])
    def transcript_fixture(
        body: SimulationTranscript, identity=Depends(expert), svc=Depends(service)
    ):
        return reply(svc.save_transcript(identity, body))

    @app.post("/api/v1/transcriptions", tags=["recordings"])
    def transcribe(body: TranscriptionRequest, identity=Depends(expert), svc=Depends(service)):
        return reply(svc.transcribe(identity, body))

    @app.get("/api/v1/transcriptions/{identifier}", tags=["recordings"])
    def transcription(identifier: str, _=Depends(expert), svc=Depends(service)):
        return svc.get("transcription", identifier)

    @app.websocket("/ws/v1/sessions/{identifier}")
    async def websocket(ws: WebSocket, identifier: str):
        # Header auth or first-frame auth keeps credentials out of access-log query strings.
        header = ws.headers.get("authorization", "")
        await ws.accept()
        try:
            message = await asyncio.wait_for(ws.receive_json(), timeout=10)
            token = header[7:] if header.startswith("Bearer ") else message.get("token")
            identity = identify(token)
            after = message.get("lastEventSequence", 0)
            if type(after) is not int or after < 0:
                raise DomainError("INVALID_REQUEST", "이벤트 순서는 0 이상의 정수입니다.", 400)
            svc = service()
            s = svc.session(identifier, identity)
            if after > len(s["events"]):
                await ws.send_json({"eventType": "resync.required", "session": s})
                after = len(s["events"])
            else:
                for ev in s["events"][after:]:
                    await ws.send_json({"eventType": "session.event", **ev})
                after = len(s["events"])
                await ws.send_json({"eventType": "session.state", "session": s})
            revision = s["revision"]
            while True:
                try:
                    incoming = await asyncio.wait_for(ws.receive_json(), timeout=0.2)
                    if incoming.get("type") == "heartbeat" and identity == "operator-01":
                        svc.heartbeat(identifier, identity)
                        await ws.send_json({"eventType": "heartbeat.ack"})
                except TimeoutError:
                    pass
                s = svc.session(identifier, identity)
                if s["revision"] != revision:
                    for ev in s["events"][after:]:
                        await ws.send_json({"eventType": "session.event", **ev})
                    after, revision = len(s["events"]), s["revision"]
                    await ws.send_json({"eventType": "session.state", "session": s})
        except DomainError as exc:
            await ws.send_json(exc.body())
            await ws.close(code=1008)
        except (TimeoutError, ValueError, TypeError, AttributeError):
            await ws.close(code=1008)
        except WebSocketDisconnect:
            pass

    return app


app = create_app()
