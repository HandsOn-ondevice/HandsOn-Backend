import asyncio
import hashlib
import threading
from copy import deepcopy
from pathlib import Path

from pydantic import ValidationError

from app import cleanup, draft_content, engine, resumption, scripted_demo
from app.adapters import (
    AgentIntents,
    BoardDraft,
    BoardStt,
    BoardTts,
    Clock,
    HardwareDevice,
    SimulatedDevice,
    SimulatedIntents,
    SttRejected,
    SttUnavailable,
    uid,
)
from app.adapters import (
    DraftUnavailable as AgentDraftUnavailable,
)
from app.catalog import LEGACY_POLICY, POLICY, PROFILE, procedure, runtime_procedure
from app.draft_generator import BoardDrafts, DraftUnavailable
from app.errors import DomainError
from app.models import CURRENT_KIT_VERSION, ExecutionPolicy, SimulationConfig
from app.storage import Database, encode
from app.transcript_policy import apply_explicit_repetitions


class Service:
    def __init__(self, settings, clock=None, device=None):
        self.settings = settings
        self.clock = clock or Clock()
        if device is not None:
            self.device = device
        elif settings.demo_scenario:
            self.device = scripted_demo.DemoDevice(
                HardwareDevice() if settings.mode == "hardware" else None
            )
        elif settings.mode == "hardware":
            self.device = HardwareDevice()
        else:
            self.device = SimulatedDevice()
        if self.device.origin != settings.mode and not (
            settings.demo_scenario and isinstance(self.device, scripted_demo.DemoDevice)
        ):
            raise ValueError("Device origin must match HANDSON_MODE")
        self.last_report = None
        self.intents = SimulatedIntents()
        if settings.agent_url and not settings.demo_scenario:
            token_file = Path(settings.agent_token_file) if settings.agent_token_file else None
            if token_file is None or not token_file.is_file():
                raise ValueError("HANDSON_AGENT_URL needs a readable HANDSON_AGENT_TOKEN_FILE")
            self.intents = AgentIntents(
                settings.agent_url, token_file.read_text(encoding="utf-8").strip(), self.intents
            )
        # The same on-device agent also structures expert transcripts into draft steps.
        self.draft_ai = None
        if isinstance(self.intents, AgentIntents):
            self.draft_ai = BoardDraft(settings.agent_url, self.intents.token)
        self.stt = None
        # (actor, requestId) -> Event for transcriptions running now; a duplicate waits for it.
        self._stt_lock = threading.Lock()
        self._stt_running = {}
        if settings.stt_url and not settings.demo_scenario:
            token_file = Path(settings.stt_token_file) if settings.stt_token_file else None
            if token_file is None or not token_file.is_file():
                raise ValueError("HANDSON_STT_URL needs a readable HANDSON_STT_TOKEN_FILE")
            self.stt = BoardStt(settings.stt_url, token_file.read_text(encoding="utf-8").strip())
        self.tts = None
        self.drafts = None
        self._draft_lock = threading.Lock()
        self._draft_running = {}
        if settings.draft_url:
            token_file = Path(settings.draft_token_file) if settings.draft_token_file else None
            if token_file is None or not token_file.is_file():
                raise ValueError("HANDSON_DRAFT_URL needs a readable HANDSON_DRAFT_TOKEN_FILE")
            self.drafts = BoardDrafts(
                settings.draft_url, token_file.read_text(encoding="utf-8").strip()
            )
        if settings.tts_url:
            token_file = Path(settings.tts_token_file) if settings.tts_token_file else None
            if token_file is None or not token_file.is_file():
                raise ValueError("HANDSON_TTS_URL needs a readable HANDSON_TTS_TOKEN_FILE")
            self.tts = BoardTts(settings.tts_url, token_file.read_text(encoding="utf-8").strip())
        if settings.demo_scenario:
            self.intents = scripted_demo.DemoIntents()
            self.stt = scripted_demo.DemoStt()
        self.db = Database(
            (settings.data_dir / "scripted-demo" if settings.demo_scenario else settings.data_dir)
            / "handson.db"
        )
        self.tasks = set()
        self.job_error = None
        with self.db.transaction() as db:
            legacy_id = "kit-distance@1.0.0"
            if not self.db.get(db, "procedure", legacy_id):
                self.db.put(
                    db,
                    "procedure",
                    legacy_id,
                    procedure(
                        version="1.0.0",
                        policy=LEGACY_POLICY,
                        profile_version="1.0.0",
                    ),
                )
            current_id = f"kit-distance@{CURRENT_KIT_VERSION}"
            if not self.db.get(db, "procedure", current_id):
                current = deepcopy(self.db.get(db, "procedure", legacy_id))
                current.update(
                    version=CURRENT_KIT_VERSION,
                    approvedVersion=CURRENT_KIT_VERSION,
                    approvedAt=self.clock.iso(),
                    approvalReason="개발용 측정 유효시간 30초 적용",
                )
                current["execution"].update(
                    staleAfterMs=POLICY["staleAfterMs"],
                    profileVersion=CURRENT_KIT_VERSION,
                )
                self.db.put(db, "procedure", current_id, current)
            if not self.db.get(db, "system", "simulation"):
                self.db.put(
                    db,
                    "system",
                    "simulation",
                    {
                        **SimulationConfig().model_dump(),
                        "sampleSequence": 0,
                        "led": "off",
                    },
                )
            # Never resume in-flight tasks, stale diagnostics or physical actions after restart.
            for s in self.db.list(db, "session"):
                if s["phase"] in cleanup.PHASES:
                    # Persisted human checks survive restart; an unreleased device needs a
                    # fresh stop response (bootId check), never a return to measurement.
                    continue
                if s["phase"] not in engine.TERMINAL:
                    engine.hold(
                        s,
                        self.clock,
                        "restart",
                        {
                            "code": "SERVICE_RESTARTED",
                            "message": "서비스 재시작 후 재점검이 필요합니다.",
                        },
                    )
                    s["clientSeenMonotonic"] = self.clock.monotonic()
                    engine.touch(s, self.clock)
                    self.db.put(db, "session", s["sessionId"], s)
            self._led(db, False)

    def _get(self, db, kind, identifier):
        value = self.db.get(db, kind, identifier)
        if value is None:
            raise DomainError("NOT_FOUND", "대상을 찾을 수 없습니다.", 404)
        return value

    def get(self, kind, identifier):
        with self.db.transaction() as db:
            return self._get(db, kind, identifier)

    def list(self, kind):
        with self.db.transaction() as db:
            return self.db.list(db, kind)

    def approved_procedures(self, environment_id="kit-lab"):
        """One latest approved version per procedure for new-work selection only."""
        latest = {}
        for p in self.list("procedure"):
            if p.get("approval") != "approved" or p.get("environmentId") != environment_id:
                continue
            old = latest.get(p["procedureId"])
            if old is None or tuple(map(int, p["version"].split("."))) > tuple(
                map(int, old["version"].split("."))
            ):
                latest[p["procedureId"]] = p
        return [latest[key] for key in sorted(latest)]

    @staticmethod
    def authorize_session(session, actor):
        if actor != "expert-01" and session["operatorId"] != actor:
            raise DomainError("FORBIDDEN", "다른 작업자의 세션입니다.", 403)
        if (
            actor == "expert-01"
            and session.get("workflowVersion") == "2.0"
            and not cleanup.published(session)
        ):
            raise DomainError("RESULT_NOT_SUBMITTED", "아직 제출되지 않은 결과입니다.", 404)

    def session(self, identifier, actor):
        s = self.get("session", identifier)
        self.authorize_session(s, actor)
        return s

    @staticmethod
    def authorize_result(session, actor):
        if actor == "expert-01" and not cleanup.published(session):
            raise DomainError("RESULT_NOT_SUBMITTED", "아직 제출되지 않은 결과입니다.", 404)

    def mutate(self, actor, request_id, scope, payload, operation):
        fingerprint = hashlib.sha256(encode([scope, payload]).encode()).hexdigest()
        with self.db.transaction() as db:
            old = db.execute(
                "SELECT fingerprint,status,response FROM requests WHERE actor=? AND id=?",
                (actor, request_id),
            ).fetchone()
            if old:
                if old[0] != fingerprint:
                    raise DomainError(
                        "REQUEST_CONFLICT", "같은 요청 ID에 다른 내용이 사용되었습니다."
                    )
                import json

                return old[1], json.loads(old[2]), True
            try:
                status, body = operation(db)
            except DomainError as exc:
                status, body = exc.status, exc.body(request_id)
            db.execute(
                "INSERT INTO requests VALUES(?,?,?,?,?)",
                (actor, request_id, fingerprint, status, encode(body)),
            )
            return status, body, False

    def _read(self, db):
        config = self._get(db, "system", "simulation")
        config["sampleSequence"] += 1
        self.db.put(db, "system", "simulation", config)
        report = self.device.read(config, self.clock, config["sampleSequence"])
        self.last_report = report
        return report

    def _led(self, db, on):
        config = self._get(db, "system", "simulation")
        result = self.device.set_led(on, config)
        config["led"] = result["state"]
        self.db.put(db, "system", "simulation", config)
        return result

    def health(self):
        with self.db.transaction() as db:
            config = self._get(db, "system", "simulation")
        return {
            "api": "alive",
            "demoScenario": self.settings.demo_scenario or None,
            "schemaVersion": "1.0",
            "executionMode": self.settings.mode,
            "dataOrigin": self.device.origin,
            "bootId": self.clock.boot_id,
            "components": {
                "storage": "ready",
                "sensor": self.sensor_status(config),
                "led": config["led"],
                "intent": "scripted-demo"
                if self.settings.demo_scenario
                else (
                    "onDeviceAgent"
                    if isinstance(self.intents, AgentIntents)
                    else "simulated:simulation-rules-v1"
                ),
                "stt": "scripted-demo"
                if self.settings.demo_scenario
                else "onDeviceStt"
                if self.stt is not None
                else "not_connected",
                "tts": "onDeviceTts" if self.tts is not None else "not_connected",
                "draft": "onDeviceDraft"
                if self.drafts is not None
                else "rules:explicit-transcript-rules-v1",
                "audio": "not_connected",
                "jobs": "error" if self.job_error else "ready",
            },
            "hardwareVerified": False,
            "hardwareVerification": "manual-verification-not-tracked-by-api",
            "lastSensorCheckAt": (self.last_report or {}).get("checkedAt"),
            "maumConnected": False,
        }

    def sensor_status(self, config):
        if self.device.origin == "simulation":
            return f"simulated:{config['scenario']}"
        if self.last_report is None:
            return "hardware:not_checked"
        sensors = {s["sensorId"]: s for s in self.last_report.get("sensors", [])}
        ready = self.last_report.get("connection") == "connected" and all(
            sensors.get(identifier, {}).get("status") == "passed"
            for identifier in ("distance-01", "light-01")
        )
        return "hardware:ready" if ready else "hardware:error"

    def latest(self):
        with self.db.transaction() as db:
            return self._read(db)

    def configure(self, actor, request):
        if self.settings.mode != "simulation":
            raise DomainError(
                "SIMULATION_DISABLED",
                "하드웨어 모드에서는 모의 시나리오를 변경할 수 없습니다.",
                409,
            )

        def operation(db):
            config = self._get(db, "system", "simulation")
            config.update(request.config.model_dump())
            self.db.put(db, "system", "simulation", config)
            for s in self.db.list(db, "session"):
                if s["phase"] in {"running", "readyToExecute"}:
                    issue = engine.sensor_issue(
                        self._read(db), s["procedure"]["execution"], self.clock
                    )
                    if config["ledFailure"]:
                        issue = {"code": "ACTUATOR_FAILURE", "message": "모의 LED 적용 실패입니다."}
                    if issue:
                        engine.hold(s, self.clock, request.requestId, issue)
                        s["actuator"] = self._led(db, False)
                        engine.touch(s, self.clock)
                        self.db.put(db, "session", s["sessionId"], s)
            return 200, {**config, "dataOrigin": "simulation"}

        return self.mutate(
            actor, request.requestId, "simulation.configure", request.model_dump(), operation
        )

    def create_session(self, actor, request):
        def operation(db):
            if actor != request.operatorId:
                raise DomainError("FORBIDDEN", "인증된 작업자와 operatorId가 다릅니다.", 403)
            active = [
                s
                for s in self.db.list(db, "session")
                if s["phase"] not in engine.TERMINAL and not cleanup.released(s)
            ]
            if active:
                raise DomainError(
                    "DEVICE_BUSY",
                    "이 회로의 미종료 세션을 먼저 재개·취소하세요.",
                    sessionId=active[0]["sessionId"],
                )
            p = self._get(db, "procedure", f"{request.procedureId}@{request.procedureVersion}")
            if p["approval"] != "approved" or p["workProfileId"] != request.workProfileId:
                raise DomainError("INVALID_PROCEDURE", "승인된 키트 절차가 필요합니다.", 400)
            p = runtime_procedure(p, self.device.origin, request.followProcedureSteps)
            s = {
                "sessionId": uid("session"),
                "operatorId": actor,
                "source": "api",
                "dataOrigin": self.device.origin,
                "executionMode": self.settings.mode,
                "schemaVersion": "1.0",
                "workflowVersion": request.workflowVersion,
                "resumePolicyVersion": request.resumePolicyVersion or "1.0",
                "procedure": p,
                "phase": "preparing",
                "revision": 0,
                "createdAt": self.clock.iso(),
                "updatedAt": self.clock.iso(),
                "checks": [
                    {"id": c["id"], "checked": False, "confirmedAt": None, "evidenceId": None}
                    for c in p["preparation"]
                ],
                "evidence": [],
                "events": [],
                "deviceChecks": [],
                "pendingJob": None,
                "holdReason": None,
                "environmentId": "kit-lab",
                "workProfile": deepcopy(PROFILE),
                "clientSeenMonotonic": self.clock.monotonic(),
                "bootId": self.clock.boot_id,
            }
            if request.workflowVersion == "2.0":
                cleanup.initialize(s)
            engine.event(s, self.clock, "sessionCreated", request.requestId)
            self.db.put(db, "session", s["sessionId"], s)
            return 201, s

        payload = request.model_dump()
        if not request.followProcedureSteps:
            payload.pop("followProcedureSteps")
        if request.resumePolicyVersion is None:
            payload.pop("resumePolicyVersion")
        if request.workflowVersion == "1.0":
            # Preserve fingerprints saved before workflowVersion existed.
            payload.pop("workflowVersion")
        return self.mutate(actor, request.requestId, "session.create", payload, operation)

    async def command(self, actor, identifier, request):
        def operation(db):
            s = self._get(db, "session", identifier)
            self.authorize_session(s, actor)
            if s.get(
                "executionMode", "simulation"
            ) != self.settings.mode and request.command.type not in {"pause", "cancel"}:
                raise DomainError(
                    "EXECUTION_MODE_MISMATCH",
                    "세션을 생성한 모드와 다릅니다. 원래 모드에서 이어가거나 취소 후 새로 생성하세요.",
                    409,
                )
            if self.job_error and request.command.type not in {
                "pause",
                "cancel",
                "setCleanupCheck",
                "submitResult",
            }:
                raise DomainError(
                    "SERVICE_UNAVAILABLE", "백그라운드 작업 오류로 재시작·재점검이 필요합니다.", 503
                )
            if s["revision"] != request.expectedRevision:
                raise DomainError(
                    "REVISION_CONFLICT",
                    "최신 세션을 조회한 뒤 새 요청을 보내세요.",
                    currentRevision=s["revision"],
                )
            if len(s["events"]) >= 10000 and request.command.type not in {"pause", "cancel"}:
                raise DomainError("SESSION_LIMIT", "세션 이벤트 한도에 도달했습니다.", 409)
            if request.command.type in cleanup.COMMANDS:
                error = None
                try:
                    cleanup.apply(
                        s,
                        request.command.model_dump(),
                        self.clock,
                        request.requestId,
                        lambda: self._led(db, False),
                    )
                except DomainError as exc:
                    error = exc
                engine.touch(s, self.clock)
                self.db.put(db, "session", identifier, s)
                return (
                    (error.status, {**error.body(request.requestId), "session": s})
                    if error
                    else (200, s)
                )
            status, error = 200, None
            before = deepcopy(s)
            try:
                engine.apply_command(
                    s,
                    request.command.model_dump(mode="json"),
                    self.clock,
                    request.requestId,
                    lambda: self._read(db),
                )
            except DomainError as exc:
                status, error = exc.status, exc
                engine.event(
                    s,
                    self.clock,
                    "commandRejected",
                    request.requestId,
                    issue={"code": exc.code, "message": exc.message},
                )
            s["clientSeenMonotonic"] = self.clock.monotonic()
            if (error is None or s["phase"] in {"held", "cancelled", "completed"}) and not (
                cleanup.released(s) or before["phase"] in engine.TERMINAL
            ):
                result = self._led(db, s["phase"] == "running")
                s["actuator"] = result
                engine.event(
                    s,
                    self.clock,
                    "actuatorApplied" if result["success"] else "actuatorFailed",
                    request.requestId,
                    result=result,
                )
                if s["phase"] == "awaitingCleanup" and error is None:
                    if not cleanup.record_stop(s, result, self.clock, request.requestId):
                        status, error = (
                            423,
                            DomainError(
                                "CLEANUP_OUTPUT_FAILED",
                                "측정은 저장됐지만 출력 종료에 실패했습니다.",
                                423,
                            ),
                        )
                elif not result["success"] and before["phase"] in cleanup.PHASES:
                    s = before
                    s["actuator"] = result
                    cleanup.record_stop(s, result, self.clock, request.requestId)
                    status, error = (
                        423,
                        DomainError(
                            "CLEANUP_OUTPUT_FAILED",
                            "출력 종료에 실패했습니다. 정리를 재시도하세요.",
                            423,
                        ),
                    )
                elif not result["success"]:
                    # Preserve the last committed cursor; an unconfirmed actuator result cannot
                    # commit measurement completion or terminal state.
                    resumption.preserve_confirmation(before, s)
                    s = before
                    s["actuator"] = result
                    issue = {
                        "code": "ACTUATOR_FAILURE",
                        "message": "LED 적용 결과를 확인하지 못했습니다.",
                    }
                    engine.hold(s, self.clock, request.requestId, issue)
                    engine.event(s, self.clock, "actuatorFailed", request.requestId, result=result)
                    status, error = 423, DomainError(issue["code"], issue["message"], 423)
            engine.touch(s, self.clock)
            self.db.put(db, "session", identifier, s)
            return (status, {**error.body(request.requestId), "session": s}) if error else (200, s)

        payload = request.model_dump(mode="json")
        if payload["command"].get("confirmation", "absent") is None:
            payload["command"].pop("confirmation")
        status, body, replay = self.mutate(
            actor,
            request.requestId,
            f"session.command:{identifier}",
            payload,
            operation,
        )
        if not replay and status == 200 and body.get("pendingJob"):
            self._spawn(self._job(identifier, body["pendingJob"]["jobId"]))
        return status, body, replay

    def _spawn(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _job(self, identifier, job_id):
        try:
            s = self.get("session", identifier)
            settling = s["procedure"]["execution"]["settlingSeconds"]
            await asyncio.sleep(max(self.settings.job_delay, settling))
            with self.db.transaction() as db:
                s = self._get(db, "session", identifier)
                job = s["pendingJob"]
                if not job or job["jobId"] != job_id or s["phase"] in engine.TERMINAL:
                    return
                engine.finish_job(s, self.clock, lambda: self._read(db))
                s["actuator"] = self._led(db, s["phase"] == "running")
                if not s["actuator"]["success"]:
                    engine.hold(
                        s,
                        self.clock,
                        "job",
                        {"code": "ACTUATOR_FAILURE", "message": "모의 LED 적용에 실패했습니다."},
                    )
                self.db.put(db, "session", identifier, s)
        except asyncio.CancelledError:
            raise
        except Exception:
            # No fabricated success or fallback to a different adapter after persistence failure.
            self.job_error = "Background operation failed; inspect server logs and restart safely"
            import logging

            logging.getLogger(__name__).exception("Background job failed")
            try:
                with self.db.transaction() as db:
                    s = self._get(db, "session", identifier)
                    if (s.get("pendingJob") or {}).get("jobId") == job_id:
                        engine.hold(
                            s,
                            self.clock,
                            "job-error",
                            {
                                "code": "JOB_FAILED",
                                "message": "측정 작업이 실패했습니다. 재시작·재점검하세요.",
                            },
                        )
                        s["actuator"] = self._led(db, False)
                        engine.touch(s, self.clock)
                        self.db.put(db, "session", identifier, s)
            except Exception:
                logging.getLogger(__name__).exception("Could not persist failed job state")

    def heartbeat(self, identifier, actor):
        with self.db.transaction() as db:
            s = self._get(db, "session", identifier)
            self.authorize_session(s, actor)
            s["clientSeenMonotonic"] = self.clock.monotonic()
            self.db.put(db, "session", identifier, s)
            return {"sessionId": identifier, "receivedAt": self.clock.iso()}

    async def monitor(self):
        while True:
            await asyncio.sleep(0.25)
            try:
                with self.db.transaction() as db:
                    for s in self.db.list(db, "session"):
                        if s["phase"] != "running":
                            continue
                        try:
                            issue = engine.sensor_issue(
                                self._read(db), s["procedure"]["execution"], self.clock
                            )
                        except Exception:
                            self.job_error = "Sensor adapter failed"
                            issue = {
                                "code": "ADAPTER_FAILURE",
                                "message": "센서 어댑터가 실패했습니다. 재점검하세요.",
                            }
                        timeout = self.settings.heartbeat_timeout
                        if timeout and self.clock.monotonic() - s["clientSeenMonotonic"] > timeout:
                            issue = {
                                "code": "CLIENT_DISCONNECTED",
                                "message": "클라이언트 응답이 끊겼습니다.",
                            }
                        if issue:
                            engine.hold(s, self.clock, "monitor", issue)
                            s["actuator"] = self._led(db, False)
                            engine.touch(s, self.clock)
                            self.db.put(db, "session", s["sessionId"], s)
            except Exception:
                self.job_error = "Monitoring failed"

    async def close(self):
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        with self.db.transaction() as db:
            for s in self.db.list(db, "session"):
                if s["phase"] not in engine.TERMINAL and s["phase"] not in cleanup.PHASES:
                    engine.hold(
                        s,
                        self.clock,
                        "shutdown",
                        {
                            "code": "SERVICE_STOPPED",
                            "message": "서비스 종료 후 재점검이 필요합니다.",
                        },
                    )
                    engine.touch(s, self.clock)
                    self.db.put(db, "session", s["sessionId"], s)
            self._led(db, False)

    def draft_create(self, actor, request):
        if self.settings.demo_scenario:
            return self._save_draft(actor, request)
        with self.db.transaction() as db:
            replay = db.execute(
                "SELECT 1 FROM requests WHERE actor=? AND id=?", (actor, request.requestId)
            ).fetchone()
        if replay:
            return self.mutate(
                actor,
                request.requestId,
                "draft.create",
                draft_content.payload(request),
                lambda db: (500, {}),
            )
        if request.generationMode == "ai" and self.drafts is None:
            raise DomainError(
                "DRAFT_NOT_CONNECTED", "절차 초안 생성 AI가 연결되지 않았습니다.", 503
            )
        if self.drafts is not None and request.generationMode != "rules":
            return self._draft_on_board(actor, request)
        return self._save_draft(actor, request)

    def _draft_on_board(self, actor, request):
        key = (actor, request.requestId)
        while True:
            with self._draft_lock:
                running = self._draft_running.get(key)
                if running is None:
                    done = self._draft_running[key] = threading.Event()
            if running is None:
                break
            if not running.wait(self.drafts.timeout + 5):
                raise DomainError("DRAFT_IN_PROGRESS", "같은 초안 생성 요청을 처리 중입니다.", 409)
        try:
            with self.db.transaction() as db:
                replay = db.execute("SELECT 1 FROM requests WHERE actor=? AND id=?", key).fetchone()
                if not replay and request.recordingId:
                    self._get(db, "recording", request.recordingId)
            if replay:
                return self.mutate(
                    actor,
                    request.requestId,
                    "draft.create",
                    draft_content.payload(request),
                    lambda db: (500, {}),
                )
            try:
                generated = self.drafts.generate(request)
            except DraftUnavailable as exc:
                raise DomainError(
                    "DRAFT_UNAVAILABLE",
                    "절차 초안 생성 AI를 사용할 수 없습니다. 다시 요청하세요.",
                    503,
                ) from exc
            return self._save_draft(actor, request, generated)
        finally:
            with self._draft_lock:
                self._draft_running.pop(key, None)
            done.set()

    def _save_draft(self, actor, request, generated=None):
        structure = None
        if generated is None and request.generationMode != "rules" and self.draft_ai is not None:
            try:
                structure = self.draft_ai.structure(request.confirmedText)
                structure = apply_explicit_repetitions(structure, request.confirmedText)
                if structure["execution"] is not None:
                    structure["execution"] = ExecutionPolicy(**structure["execution"]).model_dump()
            except (AgentDraftUnavailable, ValidationError):
                structure = None  # keep the review-only template below

        def operation(db):
            if not request.confirmedText.strip() or not request.title.strip():
                raise DomainError("INVALID_REQUEST", "제목·확인 텍스트를 입력하세요.", 400)
            if request.recordingId:
                self._get(db, "recording", request.recordingId)
            identifier = uid("procedure")
            draft = {
                "id": identifier,
                "procedureId": identifier,
                "title": request.title,
                "description": request.confirmedText,
                "confirmedText": request.confirmedText,
                "recordingId": request.recordingId,
                "environmentId": "kit-lab",
                "version": "draft",
                "status": "draft",
                "revision": 0,
                "steps": [
                    {
                        "id": "review-transcript",
                        "title": "작업 설명 검토",
                        "description": request.confirmedText,
                        "needsReview": True,
                    }
                ],
                **draft_content.content(request),
                "pendingItems": [
                    "단계를 검토하세요.",
                    "거리·반복·안정화 기준을 지정하세요.",
                    "준비물·주의사항과 원문 인식 오류를 검토하세요.",
                ],
                "execution": None,
                "stepExtraction": {"method": "review-template", "source": "backend"},
                "dataOrigin": "simulation",
                "generator": "transcript-rules-v1",
                "generation": {"mode": "rules", "modelCalled": False},
                "savedAt": self.clock.iso(),
                "createdBy": actor,
            }
            if structure is not None:
                draft.update(
                    steps=structure["steps"],
                    execution=structure["execution"],
                    pendingItems=[
                        *structure["pendingItems"],
                        "준비물·주의사항과 원문 인식 오류를 검토하세요.",
                    ],
                    stepExtraction={"method": structure["method"], "source": "onDeviceAgent"},
                )
            if generated is not None:
                draft.update(
                    steps=[{**step.model_dump(), "needsReview": True} for step in generated.steps],
                    pendingItems=list(
                        dict.fromkeys([*draft["pendingItems"], *generated.pendingItems])
                    ),
                    execution=generated.execution.model_dump() if generated.execution else None,
                    dataOrigin="onDeviceDraft",
                    generator=self.drafts.name,
                    generation={
                        "mode": "ai",
                        "modelCalled": True,
                        "modelVersion": generated.modelVersion,
                    },
                )
                for field in ("materials", "precautions"):
                    if field not in request.model_fields_set:
                        draft[field] = list(getattr(generated, field))
                        draft["contentExtraction"]["sources"][field] = "model"
                draft["contentExtraction"]["method"] = "board-procedure-generator"
            if self.settings.demo_scenario:
                draft.update(scripted_demo.draft())
            self.db.put(db, "draft", identifier, draft)
            return 201, draft

        return self.mutate(
            actor, request.requestId, "draft.create", draft_content.payload(request), operation
        )

    def draft_patch(self, actor, identifier, request):
        def operation(db):
            draft = self._get(db, "draft", identifier)
            if draft["revision"] != request.expectedRevision:
                raise DomainError("REVISION_CONFLICT", "최신 초안을 다시 조회하세요.")
            draft.update(
                revision=draft["revision"] + 1,
                savedAt=self.clock.iso(),
            )
            if "title" in request.model_fields_set:
                draft["title"] = request.title
            if "steps" in request.model_fields_set:
                draft["steps"] = [s.model_dump() for s in request.steps]
            if "pendingItems" in request.model_fields_set:
                draft["pendingItems"] = request.pendingItems
            if "execution" in request.model_fields_set:
                draft["execution"] = request.execution.model_dump()
            for field in ("materials", "precautions"):
                if field in request.model_fields_set:
                    draft[field] = list(getattr(request, field))
                    extraction = draft.setdefault("contentExtraction", {})
                    extraction.setdefault("sources", {})[field] = "edited"
                    if field == "materials":
                        extraction["ambiguousMaterials"] = False
            self.db.put(db, "draft", identifier, draft)
            return 200, draft

        return self.mutate(
            actor,
            request.requestId,
            f"draft.patch:{identifier}",
            draft_content.payload(request),
            operation,
        )

    def approve(self, actor, identifier, request):
        def operation(db):
            draft = self._get(db, "draft", identifier)
            if draft["revision"] != request.expectedRevision:
                raise DomainError("REVISION_CONFLICT", "최신 초안을 다시 조회하세요.")
            if (
                draft["pendingItems"]
                or any(s["needsReview"] for s in draft["steps"])
                or not draft["execution"]
            ):
                raise DomainError(
                    "REVIEW_REQUIRED", "미확정 항목·단계·실행 기준을 먼저 검토하세요.", 422
                )
            versions = [p for p in self.db.list(db, "procedure") if p["procedureId"] == identifier]
            version = f"{len(versions) + 1}.0.0"
            p = procedure(identifier, version, draft["title"], draft["execution"])
            p.update(
                steps=[s["description"] for s in draft["steps"]],
                reviewedSteps=deepcopy(draft["steps"]),
                stepCount=len(draft["steps"]),
                description=draft["description"],
                approvedBy=actor,
                approvedAt=self.clock.iso(),
                approvalReason=request.reason,
                draftRevision=draft["revision"],
                materials=deepcopy(draft.get("materials", [])),
                equipment=deepcopy(draft.get("materials", [])),
                precautions=deepcopy(draft.get("precautions", [])),
                generator=draft.get("generator", "simulation-template-v1"),
                generation=deepcopy(
                    draft.get("generation", {"mode": "rules", "modelCalled": False})
                ),
            )
            p = runtime_procedure(p, self.device.origin)
            self.db.put(db, "procedure", f"{identifier}@{version}", p)
            return 201, p

        return self.mutate(
            actor,
            request.requestId,
            f"procedure.approve:{identifier}",
            request.model_dump(),
            operation,
        )

    def save_transcript(self, actor, request):
        def operation(db):
            self._get(db, "recording", request.recordingId)
            data = {
                "recordingId": request.recordingId,
                "text": request.text,
                "dataOrigin": "simulation",
                "providedBy": actor,
                "savedAt": self.clock.iso(),
            }
            self.db.put(db, "fixtureTranscript", request.recordingId, data)
            return 200, data

        return self.mutate(
            actor, request.requestId, "simulation.transcript", request.model_dump(), operation
        )

    def transcribe(self, actor, request):
        if self.stt is not None:
            return self._transcribe_on_board(actor, request)

        def operation(db):
            self._get(db, "recording", request.recordingId)
            fixture = self.db.get(db, "fixtureTranscript", request.recordingId)
            if not fixture:
                raise DomainError(
                    "STT_NOT_CONNECTED",
                    "마음AI STT 미연결입니다. 모의 텍스트를 먼저 등록하세요.",
                    503,
                )
            result = {
                "id": uid("transcription"),
                "recordingId": request.recordingId,
                "status": "completed",
                "text": fixture["text"],
                "dataOrigin": "simulation",
                "provider": "explicit-transcript-fixture",
                "completedAt": self.clock.iso(),
            }
            self.db.put(db, "transcription", result["id"], result)
            return 201, result

        return self.mutate(
            actor, request.requestId, "transcription.create", request.model_dump(), operation
        )

    def _transcribe_on_board(self, actor, request):
        """Run board STT once per request ID, even when the same request arrives twice at once."""
        key = (actor, request.requestId)
        while True:
            with self._stt_lock:
                running = self._stt_running.get(key)
                if running is None:
                    done = self._stt_running[key] = threading.Event()
            if running is None:
                break
            # The same request is being transcribed: wait, then reuse its stored outcome.
            if not running.wait(self.stt.timeout + 5):
                raise DomainError(
                    "STT_IN_PROGRESS",
                    "같은 전사 요청을 처리하고 있습니다. 잠시 뒤 다시 확인하세요.",
                    409,
                )
        try:
            return self._transcribe_once(actor, request)
        finally:
            with self._stt_lock:
                self._stt_running.pop(key, None)
            done.set()

    def _transcribe_once(self, actor, request):
        scope, payload = "transcription.create", request.model_dump()
        with self.db.transaction() as db:
            replay = db.execute(
                "SELECT 1 FROM requests WHERE actor=? AND id=?", (actor, request.requestId)
            ).fetchone()
            if not replay:
                metadata = self._get(db, "recording", request.recordingId)
                row = db.execute(
                    "SELECT content FROM audio_blobs WHERE id=?", (request.recordingId,)
                ).fetchone()
                if not row:
                    raise DomainError("NOT_FOUND", "원본 녹음이 없습니다.", 404)
        if replay:
            # Same request ID: return (or reject) the stored outcome without running STT again.
            return self.mutate(actor, request.requestId, scope, payload, lambda db: (500, {}))
        # STT runs outside any DB transaction so other requests are not blocked meanwhile.
        try:
            heard, rejected = self.stt.transcribe(row[0], metadata["mimeType"]), None
        except SttRejected as exc:
            heard, rejected = None, exc
        except SttUnavailable as exc:
            # Not stored: the same request ID can be retried once the board STT answers.
            raise DomainError(
                "STT_UNAVAILABLE",
                "보드 음성 인식을 사용할 수 없습니다. 잠시 뒤 다시 요청하세요.",
                503,
            ) from exc

        def operation(db):
            self._get(db, "recording", request.recordingId)
            if rejected is not None:
                raise DomainError(
                    rejected.code, rejected.message or "변환할 수 없는 녹음입니다.", rejected.status
                )
            result = {
                "id": uid("transcription"),
                "recordingId": request.recordingId,
                "status": "completed",
                "text": heard["text"].strip(),
                "dataOrigin": "simulation" if self.settings.demo_scenario else "onDeviceStt",
                "provider": self.stt.name,
                "model": heard.get("model"),
                "durationSec": heard.get("durationSec"),
                "segments": heard.get("segments", []),
                "completedAt": self.clock.iso(),
            }
            self.db.put(db, "transcription", result["id"], result)
            return 201, result

        return self.mutate(actor, request.requestId, scope, payload, operation)

    def review(self, actor, identifier, request):
        def operation(db):
            s = self._get(db, "session", identifier)
            if not cleanup.published(s):
                raise DomainError("INVALID_STATE", "완료된 결과만 검토할 수 있습니다.")
            review = {
                "id": uid("review"),
                "sessionId": identifier,
                "reviewedBy": actor,
                "reviewedAt": self.clock.iso(),
                "decision": request.decision,
                "comment": request.comment,
            }
            s.setdefault("reviews", []).append(review)
            engine.event(s, self.clock, "resultReviewed", request.requestId, review=review)
            engine.touch(s, self.clock)
            self.db.put(db, "session", identifier, s)
            return 200, review

        return self.mutate(
            actor, request.requestId, f"result.review:{identifier}", request.model_dump(), operation
        )

    def homes(self, actor):
        sessions = self.list("session")
        procedures = self.list("procedure")
        if actor == "expert-01":
            return {
                "displayName": "숙련자",
                "dataOrigin": self.device.origin,
                "procedures": [
                    {
                        "id": p["procedureId"],
                        "title": p["title"],
                        "status": p["status"],
                        "version": p["version"],
                        "updatedLabel": p.get("approvedAt", p.get("savedAt")),
                        "summary": "모의 실행용 절차",
                    }
                    for p in procedures + self.list("draft")
                ],
                "results": [
                    {
                        "id": s["sessionId"],
                        "procedureId": s["procedure"]["procedureId"],
                        "procedureTitle": s["procedure"]["title"],
                        "studentName": s["operatorId"],
                        "deviceName": f"Orange Pi ({s.get('executionMode', 'simulation')})",
                        "dataOrigin": s.get("dataOrigin", "simulation"),
                        "executionMode": s.get("executionMode", "simulation"),
                        "status": "reviewed" if s.get("reviews") else "pending",
                        "summary": f"유효 측정 {self.count(s)}회",
                        "submittedLabel": s.get("submittedAt", s["updatedAt"]),
                    }
                    for s in sessions
                    if cleanup.published(s)
                ],
                "recentWork": [],
            }
        own = [s for s in sessions if s["operatorId"] == actor]
        pending = sorted(
            (s for s in own if s["phase"] not in engine.TERMINAL),
            key=lambda s: (not cleanup.released(s), s["createdAt"]),
            reverse=True,
        )
        active = next(iter(pending), None)
        return {
            "researcherName": "작업자",
            "deviceStatus": "connected",
            "dataOrigin": self.device.origin,
            "pendingSessions": [
                {
                    "sessionId": s["sessionId"],
                    "phase": s["phase"],
                    "workflowVersion": s.get("workflowVersion", "1.0"),
                }
                for s in pending
            ],
            "ongoingSession": {
                "id": active["sessionId"],
                "title": active["procedure"]["title"],
                "procedureVersion": active["procedure"]["version"],
                "environmentId": "kit-lab",
                "deviceId": "orange-pi-01",
                "status": "held" if active["phase"] == "held" else "running",
                "phase": active["phase"],
                "workflowVersion": active.get("workflowVersion", "1.0"),
                "resultId": active.get("resultId"),
                "dataOrigin": active.get("dataOrigin", "simulation"),
                "executionMode": active.get("executionMode", "simulation"),
                "savedAtLabel": active["updatedAt"],
                "conditionProgress": self.count(active),
                "completedCycles": self.count(active),
                "totalCycles": self.total(active),
            }
            if active
            else None,
            "approvedProcedures": [
                {
                    "id": p["procedureId"],
                    "title": p["title"],
                    "version": p["version"],
                    "equipmentLabel": "지급 키트",
                    "stepCount": p["stepCount"],
                }
                for p in self.approved_procedures()
            ],
            "recentResults": [
                {
                    "id": s["sessionId"],
                    "sessionId": s["sessionId"],
                    "title": s["procedure"]["title"],
                    "completedAtLabel": s["completedAt"],
                    "status": "complete",
                }
                for s in own
                if cleanup.published(s)
            ],
        }

    @staticmethod
    def count(s):
        return sum(a["status"] == "valid" for a in (s.get("execution") or {}).get("attempts", []))

    @staticmethod
    def total(s):
        return sum(c["repetitions"] for c in s["procedure"]["execution"]["conditions"])
