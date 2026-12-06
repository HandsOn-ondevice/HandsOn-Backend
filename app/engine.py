from copy import deepcopy
from datetime import datetime
from math import isfinite

from app import resumption
from app.adapters import uid
from app.errors import DomainError

TERMINAL = {"completed", "cancelled"}
CHECK_IDS = ["materials", "device", "powerOff", "wiring", "distance"]


def event(session, clock, event_type, request_id, **fields):
    item = {
        "eventId": uid("event"),
        "eventSequence": len(session["events"]) + 1,
        "sessionId": session["sessionId"],
        "type": event_type,
        "requestId": request_id,
        "occurredAt": clock.iso(),
        "source": "api",
        "dataOrigin": session.get("dataOrigin", "simulation"),
        "ruleVersion": "kit-rules-1.0.0",
        **fields,
    }
    session["events"].append(item)
    return item


def evidence(session, clock, action, kind, **fields):
    item = {
        "evidenceId": uid("evidence"),
        "sessionId": session["sessionId"],
        "kind": kind,
        "actorId": session["operatorId"] if kind == "human" else "edge-service",
        "action": action,
        "recordedAt": clock.iso(),
        "source": "api",
        "dataOrigin": session.get("dataOrigin", "simulation"),
        **fields,
    }
    session["evidence"].append(item)
    return item


def touch(session, clock):
    session["revision"] += 1
    session["updatedAt"] = clock.iso()


def sensor_issue(report, policy, clock, requested_at=None):
    if report.get("deviceId") != "orange-pi-01":
        return {"code": "DEVICE_MISMATCH", "message": "다른 게이트웨이의 응답입니다."}
    if report.get("connection") != "connected":
        return {"code": "SENSOR_DISCONNECTED", "message": "센서가 연결되지 않았습니다."}
    sensors = [s for s in report.get("sensors", []) if s.get("sensorId") == "distance-01"]
    if len(sensors) != 1:
        return {"code": "SENSOR_MISSING", "message": "필수 센서 응답이 없습니다."}
    sensor = sensors[0]
    if sensor.get("status") != "passed":
        return sensor.get("issue") or {"code": "SENSOR_ERROR", "message": "센서 오류입니다."}
    readings = [r for r in sensor.get("readings", []) if r.get("metricId") == "distance"]
    if len(readings) != 1:
        return {"code": "INVALID_READING", "message": "거리 측정이 누락되었습니다."}
    r = readings[0]
    value = r.get("value")
    if type(value) not in (int, float) or not isfinite(value) or r.get("unit") != "cm":
        return {"code": "INVALID_READING", "message": "유효한 숫자와 cm 단위가 필요합니다."}
    try:
        observed = datetime.fromisoformat(r["observedAt"].replace("Z", "+00:00"))
        age = (clock.now() - observed).total_seconds() * 1000
        if age < 0:
            return {"code": "INVALID_READING_TIME", "message": "미래 시각의 측정값입니다."}
        if age > policy["staleAfterMs"]:
            return {"code": "SENSOR_STALE", "message": "측정값이 오래되었습니다."}
        if requested_at and observed < datetime.fromisoformat(requested_at.replace("Z", "+00:00")):
            return {"code": "SENSOR_STALE", "message": "현재 시도 이전의 측정값입니다."}
    except (ValueError, KeyError, TypeError):
        return {"code": "INVALID_READING_TIME", "message": "측정 시각이 잘못되었습니다."}
    if r.get("bootId") != clock.boot_id:
        return {"code": "SENSOR_STALE", "message": "이전 프로세스의 측정값입니다."}
    if not policy["distanceMinCm"] <= value <= policy["distanceMaxCm"]:
        return {
            "code": "DISTANCE_OUT_OF_RANGE",
            "message": f"현재 거리 {value:g}cm입니다. 대상물을 "
            f"{policy['distanceMinCm']:g}~{policy['distanceMaxCm']:g}cm에 맞춘 뒤 다시 점검하세요.",
        }
    light_sensors = [s for s in report.get("sensors", []) if s.get("sensorId") == "light-01"]

    if len(light_sensors) != 1:
        return {
            "code": "LIGHT_SENSOR_MISSING",
            "message": "조도 센서 응답이 없습니다.",
        }

    light_sensor = light_sensors[0]

    if light_sensor.get("status") != "passed":
        return light_sensor.get("issue") or {
            "code": "LIGHT_SENSOR_ERROR",
            "message": "조도 센서 오류입니다.",
        }

    light_readings = [
        r for r in light_sensor.get("readings", []) if r.get("metricId") == "lightRaw"
    ]

    if len(light_readings) != 1:
        return {
            "code": "INVALID_LIGHT_READING",
            "message": "조도 측정값이 누락되었습니다.",
        }

    light = light_readings[0]
    light_value = light.get("value")

    if (
        type(light_value) not in (int, float)
        or not isfinite(light_value)
        or light.get("unit") != "adc"
    ):
        return {
            "code": "INVALID_LIGHT_READING",
            "message": "유효한 조도 측정값이 필요합니다.",
        }

    if light_value < policy["lightMinRaw"]:
        return {
            "code": "LIGHT_TOO_DARK",
            "message": f"현재 조도 {light_value:g} ADC입니다. 기준 {policy['lightMinRaw']} "
            "ADC 이상이 되도록 주변을 밝게 한 뒤 다시 점검하세요.",
        }

    return None


def cursor_for(session, index):
    positions = [
        (c, trial)
        for c in session["procedure"]["execution"]["conditions"]
        for trial in range(1, c["repetitions"] + 1)
    ]
    if index >= len(positions):
        return None
    condition, trial = positions[index]
    return {
        "cursorId": uid("cursor"),
        "stepId": "distance-measurement",
        "conditionId": condition["id"],
        "trialIndex": trial,
    }


def current_cursor(session, cursor_id):
    execution = session.get("execution") or {}
    cursor = execution.get("cursor")
    if not cursor or cursor["cursorId"] != cursor_id:
        raise DomainError("CURSOR_CONFLICT", "현재 조건·회차와 일치하지 않습니다.")
    return cursor


def latest_attempt(session):
    execution = session.get("execution") or {}
    cursor = execution.get("cursor")
    if not cursor:
        return None
    return next(
        (
            a
            for a in reversed(execution["attempts"])
            if a["cursor"]["cursorId"] == cursor["cursorId"]
        ),
        None,
    )


def new_sample(session, clock, request_id, purpose="measurement", recovery=None):
    old = latest_attempt(session)
    if old and old["status"] in {"sampling", "ready", "waiting"}:
        old["status"] = "superseded"
    attempt = {
        "attemptId": uid("sample"),
        "purpose": purpose,
        "cursor": deepcopy(session["execution"]["cursor"]),
        "status": "sampling",
        "requestedAt": clock.iso(),
    }
    if recovery:
        attempt["recoveryId"] = recovery["recoveryId"]
    session["execution"]["attempts"].append(attempt)
    session["pendingJob"] = {
        "jobId": uid("job"),
        "kind": "sample",
        "attemptId": attempt["attemptId"],
        "requestId": request_id,
    }
    event(
        session,
        clock,
        "executionSampleRequested",
        request_id,
        attemptId=attempt["attemptId"],
        cursor=attempt["cursor"],
    )
    return attempt


def hold(session, clock, request_id, issue):
    if session["phase"] in TERMINAL:
        return
    if session["phase"] != "held":
        session["resumePhase"] = session["phase"]
    session["phase"], session["holdReason"] = "held", issue
    session["pendingJob"] = None
    attempt = latest_attempt(session)
    if attempt and attempt["status"] in {"sampling", "ready", "waiting"}:
        attempt.update(status="held", issue=issue)
    if session.get("execution"):
        session["execution"]["pendingVoice"] = None
    for check in session["deviceChecks"]:
        if check["status"] == "checking":
            check.update(status="failed", issue=issue, completedAt=clock.iso())
    resumption.record_hold(session, clock, request_id)


def apply_command(session, command, clock, request_id, diagnostics):
    kind = command["type"]
    policy = session["procedure"]["execution"]
    if session["phase"] in TERMINAL:
        raise DomainError("INVALID_STATE", "종료된 세션은 변경할 수 없습니다.")
    if kind == "cancel":
        session.update(phase="cancelled", pendingJob=None, cancelledAt=clock.iso())
        if session.get("execution"):
            session["execution"]["pendingVoice"] = None
        event(session, clock, "sessionCancelled", request_id)
        return
    if kind == "pause":
        if session["phase"] != "running":
            raise DomainError("INVALID_STATE", "실행 중에만 일시정지할 수 있습니다.")
        hold(
            session,
            clock,
            request_id,
            {"code": "USER_PAUSED", "message": "작업자가 일시정지했습니다."},
        )
        return
    if kind == "resume":
        if session["phase"] != "held":
            raise DomainError("INVALID_STATE", "보류 중인 세션만 재개할 수 있습니다.")
        confirmation_id = resumption.confirm(session, command, clock, request_id)
        report = diagnostics()
        issue = sensor_issue(report, policy, clock)
        resumption.check(session, report, issue, clock, request_id, confirmation_id)
        if issue:
            raise DomainError(issue["code"], issue["message"], 423)
        if not session.get("execution"):
            session["phase"] = (
                "preparing"
                if resumption.strict(session) and session.get("resumePhase") == "preparing"
                else "awaitingDeviceCheck"
            )
            session["checks"][-1].update(checked=False, confirmedAt=None, evidenceId=None)
        else:
            session["phase"] = "running"
            session["execution"]["needsRemeasurement"] = False
            # The pre-pause attempt is held; a fresh explicit sample is still required.
        session["holdReason"] = None
        resumption.resolved(session, clock)
        event(session, clock, "sessionResumed", request_id)
        return
    if kind == "setPreparationCheck":
        if session["phase"] != "preparing" or command["checkId"] not in CHECK_IDS:
            raise DomainError("CHECK_NOT_EDITABLE", "사람 확인은 준비 중에만 변경할 수 있습니다.")
        check = next(c for c in session["checks"] if c["id"] == command["checkId"])
        check["checked"] = command["checked"]
        ev = evidence(
            session,
            clock,
            "confirmed" if check["checked"] else "revoked",
            "human",
            checkId=check["id"],
        )
        check.update(
            confirmedAt=ev["recordedAt"] if check["checked"] else None, evidenceId=ev["evidenceId"]
        )
        event(
            session,
            clock,
            "checkConfirmed" if check["checked"] else "checkRevoked",
            request_id,
            checkId=check["id"],
            evidenceId=ev["evidenceId"],
        )
        return
    if kind == "completePreparation":
        if session["phase"] != "preparing" or not all(c["checked"] for c in session["checks"][:-1]):
            raise DomainError("PREPARATION_INCOMPLETE", "작업자의 준비 확인 5개가 필요합니다.")
        session["phase"] = "awaitingDeviceCheck"
        evidence(session, clock, "preparationCompleted", "program")
        event(session, clock, "preparationCompleted", request_id)
        return
    if kind == "startDeviceCheck":
        if (
            session["phase"] not in {"awaitingDeviceCheck", "readyToExecute"}
            or session["pendingJob"]
        ):
            raise DomainError("INVALID_STATE", "지금은 장치 점검을 시작할 수 없습니다.")
        attempt = {"attemptId": uid("check"), "status": "checking", "startedAt": clock.iso()}
        session["deviceChecks"].append(attempt)
        session["checks"][-1].update(checked=False, confirmedAt=None, evidenceId=None)
        session["phase"] = "awaitingDeviceCheck"
        session["pendingJob"] = {
            "jobId": uid("job"),
            "kind": "deviceCheck",
            "attemptId": attempt["attemptId"],
            "requestId": request_id,
        }
        event(session, clock, "deviceCheckStarted", request_id, attemptId=attempt["attemptId"])
        return
    if kind == "startExecution":
        if session["phase"] != "readyToExecute" or not session["checks"][-1]["checked"]:
            raise DomainError("INVALID_STATE", "장치 점검 통과 후 시작하세요.")
        last = session["deviceChecks"][-1]
        if (
            last.get("bootId") != clock.boot_id
            or (clock.monotonic() - last.get("completedMonotonic", 0)) * 1000
            > policy["checkValidityMs"]
        ):
            session["phase"] = "awaitingDeviceCheck"
            session["checks"][-1].update(checked=False, confirmedAt=None, evidenceId=None)
            raise DomainError("CHECK_EXPIRED", "점검 유효 시간이 지났습니다. 재점검하세요.", 423)
        report = diagnostics()
        issue = sensor_issue(report, policy, clock)
        if issue:
            session["phase"] = "awaitingDeviceCheck"
            session["checks"][-1].update(checked=False, confirmedAt=None, evidenceId=None)
            session["deviceChecks"].append(
                {
                    "attemptId": uid("check"),
                    "status": "failed",
                    "startedAt": clock.iso(),
                    "completedAt": clock.iso(),
                    "report": report,
                    "issue": issue,
                }
            )
            raise DomainError(issue["code"], issue["message"], 423)
        session["phase"] = "running"
        session["execution"] = {
            "cursor": cursor_for(session, 0),
            "attempts": [],
            "recoveries": [],
            "pendingVoice": None,
            "voiceResolutions": [],
            "needsRemeasurement": False,
            "procedureStepIndex": 0,
        }
        evidence(session, clock, "executionStarted", "program")
        event(session, clock, "executionStarted", request_id)
        return
    if kind == "requestRecovery":
        current_cursor(session, command["cursorId"])
        old = next(
            (
                a
                for a in session["execution"]["attempts"]
                if a["attemptId"] == command["blockedAttemptId"]
            ),
            None,
        )
        if (
            session["phase"] != "held"
            or not old
            or old["status"] not in {"held", "error"}
            or old["cursor"]["cursorId"] != command["cursorId"]
        ):
            raise DomainError("INVALID_STATE", "현재 보류 회차의 실패한 측정이 필요합니다.")
        if session["pendingJob"]:
            raise DomainError("INVALID_STATE", "이미 복구 확인 중입니다.")
        confirmation_id = resumption.confirm(session, command, clock, request_id)
        recovery = {
            "recoveryId": uid("recovery"),
            "blockedAttemptId": old["attemptId"],
            "cursor": deepcopy(old["cursor"]),
            "requestedAt": clock.iso(),
            "status": "checking",
            "confirmationEvidenceId": confirmation_id,
        }
        attempt = new_sample(session, clock, request_id, "recoveryCheck", recovery)
        recovery["sampleAttemptId"] = attempt["attemptId"]
        session["execution"]["recoveries"].append(recovery)
        evidence(session, clock, "recoveryRequested", "program", attemptId=attempt["attemptId"])
        event(session, clock, "recoveryRequested", request_id, recoveryId=recovery["recoveryId"])
        return
    if session["phase"] != "running":
        raise DomainError("INVALID_STATE", "실행 중 상태가 아닙니다.")
    execution = session["execution"]
    if session["pendingJob"]:
        raise DomainError("INVALID_STATE", "측정 결과를 기다려 주세요.")
    if kind in {"dismissVoiceClarification", "resolveVoiceClarification"}:
        pending = execution["pendingVoice"]
        if not pending or pending["commandId"] != command["commandId"]:
            raise DomainError("INVALID_STATE", "현재 음성 확인 요청과 다릅니다.")
        choice = command.get("choice", "cancel")
        execution["pendingVoice"] = None
        ev = evidence(
            session,
            clock,
            "voiceClarificationCancelled" if choice == "cancel" else "voiceClarificationConfirmed",
            "human",
            commandId=pending["commandId"],
        )
        resolution = {
            **pending,
            "choice": choice,
            "resolvedAt": clock.iso(),
            "evidenceId": ev["evidenceId"],
        }
        if choice == "remeasure":
            attempt = new_sample(session, clock, request_id)
            resolution["replacementAttemptId"] = attempt["attemptId"]
        execution["voiceResolutions"].append(resolution)
        event(
            session,
            clock,
            "voiceClarificationResolved",
            request_id,
            commandId=pending["commandId"],
            voiceChoice=choice,
        )
        return
    current_cursor(session, command["cursorId"])
    if execution["pendingVoice"]:
        raise DomainError("CLARIFICATION_REQUIRED", "먼저 음성 확인 요청을 처리하세요.", 422)
    if kind == "requestVoiceClarification":
        if execution["needsRemeasurement"] or not command["utterance"].strip():
            raise DomainError("INVALID_STATE", "재측정이 필요하거나 발화가 비어 있습니다.")
        old = latest_attempt(session)
        execution["pendingVoice"] = {
            "commandId": uid("voice"),
            "cursor": deepcopy(execution["cursor"]),
            "utterance": command["utterance"],
            "createdAt": clock.iso(),
            "source": "api",
            "dataOrigin": session.get("dataOrigin", "simulation"),
            "sampleAttemptId": old["attemptId"] if old else None,
        }
        event(session, clock, "voiceClarificationRequested", request_id)
        return
    if kind == "requestRecoveryRemeasurement":
        recovery = next(
            (r for r in execution["recoveries"] if r["recoveryId"] == command["recoveryId"]), None
        )
        if not recovery or recovery["status"] != "recovered" or not execution["needsRemeasurement"]:
            raise DomainError("INVALID_STATE", "현재 복구 확인에 대응하는 재측정이 필요합니다.")
        if recovery["cursor"]["cursorId"] != command["cursorId"]:
            raise DomainError("CURSOR_CONFLICT", "다른 회차의 복구입니다.")
        execution["needsRemeasurement"] = False
        new_sample(session, clock, request_id, "remeasurement", recovery)
        return
    if kind == "requestExecutionSample":
        # Explicit user resume allows a new measurement, never acceptance of the recovery reading.
        if execution["needsRemeasurement"] and execution["recoveries"]:
            raise DomainError("REMEASUREMENT_REQUIRED", "복구 후 재측정 명령을 사용하세요.")
        execution["needsRemeasurement"] = False
        new_sample(session, clock, request_id)
        return
    if kind == "confirmProcedureStep":
        steps = policy.get("procedureSteps", [])
        index = execution.get("procedureStepIndex", 0)
        if index >= len(steps) or steps[index]["id"] != command["stepId"]:
            raise DomainError("PROCEDURE_STEP_CONFLICT", "현재 절차 단계를 다시 확인하세요.")
        if steps[index]["requiresMeasurement"]:
            attempt = latest_attempt(session)
            if not attempt or attempt["status"] != "ready" or attempt["purpose"] == "recoveryCheck":
                raise DomainError("REMEASUREMENT_REQUIRED", "현재 회차의 측정값을 먼저 확인하세요.")
            if (clock.monotonic() - attempt.get("sampleMonotonic", 0)) * 1000 > policy[
                "staleAfterMs"
            ]:
                raise DomainError("SENSOR_STALE", "측정값이 오래되었습니다. 다시 측정하세요.", 423)
            issue = sensor_issue(attempt["report"]["diagnostics"], policy, clock)
            if issue:
                raise DomainError(issue["code"], issue["message"], 423)
        ev = evidence(
            session,
            clock,
            "procedureStepConfirmed",
            "human",
            stepId=command["stepId"],
            cursor=deepcopy(execution["cursor"]),
        )
        event(
            session,
            clock,
            "procedureStepConfirmed",
            request_id,
            stepId=command["stepId"],
            evidenceId=ev["evidenceId"],
        )
        execution["procedureStepIndex"] = index + 1
        return
    if kind == "completeExecutionStep":
        if execution.get("procedureStepIndex", 0) < len(policy.get("procedureSteps", [])):
            raise DomainError(
                "PROCEDURE_STEPS_INCOMPLETE", "실험 순서대로 각 단계를 확인하세요.", 422
            )
        attempt = latest_attempt(session)
        if not attempt or attempt["attemptId"] != command["sampleAttemptId"]:
            raise DomainError("ATTEMPT_CONFLICT", "현재 회차의 최신 측정이 필요합니다.")
        if (
            attempt["status"] != "ready"
            or attempt["purpose"] == "recoveryCheck"
            or execution["needsRemeasurement"]
        ):
            raise DomainError("REMEASUREMENT_REQUIRED", "새 유효 측정 후 완료를 확인하세요.")
        issue = sensor_issue(
            attempt["report"]["diagnostics"], policy, clock, attempt["requestedAt"]
        )
        if (
            attempt.get("bootId") != clock.boot_id
            or (clock.monotonic() - attempt.get("sampleMonotonic", 0)) * 1000
            > policy["staleAfterMs"]
        ):
            issue = {"code": "SENSOR_STALE", "message": "측정값의 유효 시간이 지났습니다."}
        issue = issue or sensor_issue(diagnostics(), policy, clock)
        if issue:
            hold(session, clock, request_id, issue)
            raise DomainError(issue["code"], issue["message"], 423)
        attempt.update(status="valid", confirmedAt=clock.iso())
        evidence(
            session,
            clock,
            "measurementConfirmed",
            "human",
            attemptId=attempt["attemptId"],
            cursor=attempt["cursor"],
        )
        ev = evidence(
            session,
            clock,
            "measurementAccepted",
            "sensor",
            attemptId=attempt["attemptId"],
            cursor=attempt["cursor"],
            diagnostics=attempt["report"]["diagnostics"],
        )
        event(
            session,
            clock,
            "measurementAccepted",
            request_id,
            attemptId=attempt["attemptId"],
            cursor=attempt["cursor"],
            evidenceId=ev["evidenceId"],
        )
        count = sum(a["status"] == "valid" for a in execution["attempts"])
        execution["cursor"] = cursor_for(session, count)
        execution["procedureStepIndex"] = 0
        if execution["cursor"] is None:
            if session.get("workflowVersion") == "2.0":
                session.update(phase="awaitingCleanup", measurementCompletedAt=clock.iso())
                event(session, clock, "measurementCompleted", request_id)
            else:
                session.update(phase="completed", completedAt=clock.iso())
                event(session, clock, "sessionCompleted", request_id)
        return
    raise DomainError("INVALID_COMMAND", "허용되지 않은 명령입니다.", 400)


def finish_job(session, clock, diagnostics):
    job = session["pendingJob"]
    if not job:
        return
    report = diagnostics()
    policy = session["procedure"]["execution"]
    if job["kind"] == "deviceCheck":
        attempt = session["deviceChecks"][-1]
        issue = sensor_issue(report, policy, clock, attempt["startedAt"])
        attempt.update(
            status="failed" if issue else "passed",
            completedAt=clock.iso(),
            report=report,
            completedMonotonic=clock.monotonic(),
            bootId=clock.boot_id,
        )
        if issue:
            attempt["issue"] = issue
        action = "deviceCheckFailed" if issue else "deviceCheckPassed"
        ev = evidence(
            session,
            clock,
            action,
            "sensor",
            checkId="communication",
            attemptId=attempt["attemptId"],
            diagnostics=report,
        )
        session["checks"][-1].update(
            checked=not issue, confirmedAt=clock.iso(), evidenceId=ev["evidenceId"]
        )
        session["phase"] = "awaitingDeviceCheck" if issue else "readyToExecute"
        event(
            session,
            clock,
            action,
            job["requestId"],
            attemptId=attempt["attemptId"],
            evidenceId=ev["evidenceId"],
        )
    else:
        attempt = next(
            a for a in session["execution"]["attempts"] if a["attemptId"] == job["attemptId"]
        )
        issue = sensor_issue(report, policy, clock, attempt["requestedAt"])
        attempt.update(
            status="held" if issue else "ready",
            receivedAt=clock.iso(),
            bootId=clock.boot_id,
            sampleMonotonic=clock.monotonic(),
            report={
                "attemptId": attempt["attemptId"],
                "cursorId": attempt["cursor"]["cursorId"],
                "source": "api",
                "dataOrigin": session.get("dataOrigin", "simulation"),
                "stability": "stable",
                "diagnostics": report,
            },
        )
        if issue:
            attempt["issue"] = issue
            hold(session, clock, job["requestId"], issue)
        if attempt["purpose"] == "recoveryCheck":
            recovery = next(
                r
                for r in session["execution"]["recoveries"]
                if r["sampleAttemptId"] == attempt["attemptId"]
            )
            recovery.update(status="failed" if issue else "recovered", completedAt=clock.iso())
            if issue:
                recovery["issue"] = issue
            else:
                session.update(phase="running", holdReason=None)
                resumption.resolved(session, clock)
                session["execution"]["needsRemeasurement"] = True
            evidence(session, clock, "recoveryChecked", "sensor", attemptId=attempt["attemptId"])
            event(
                session, clock, "recoveryFailed" if issue else "recoverySucceeded", job["requestId"]
            )
        event(
            session,
            clock,
            "executionSampleRejected" if issue else "executionSampleReceived",
            job["requestId"],
            attemptId=attempt["attemptId"],
        )
    session["pendingJob"] = None
    touch(session, clock)
