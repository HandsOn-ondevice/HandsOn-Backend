"""Version 2 cleanup evidence and explicit result publication; no sensor reads on submit."""

from datetime import datetime, timedelta

from app import engine
from app.adapters import uid
from app.errors import DomainError

PHASES = {"awaitingCleanup", "readyToSubmit"}
CHECKS = ("powerOff", "cables", "storage")
COMMANDS = {"requestCleanup", "setCleanupCheck", "submitResult"}
VALIDITY_MS = 30000


def published(session):
    return session["phase"] == "completed" and (
        session.get("workflowVersion", "1.0") != "2.0"
        or session.get("submission", {}).get("status") == "submitted"
    )


def released(session):
    return bool((session.get("cleanup") or {}).get("deviceReleasedAt"))


def initialize(session):
    session["cleanup"] = {
        "attempts": [],
        "checks": [
            {"id": name, "checked": False, "confirmedAt": None, "evidenceId": None}
            for name in CHECKS
        ],
        "deviceReleasedAt": None,
    }
    session["submission"] = {"status": "not_submitted", "submittedAt": None, "resultId": None}


def record_stop(session, result, clock, request_id):
    cleanup = session["cleanup"]
    passed = result.get("success") is True and result.get("state") == "off"
    attempt = {
        "attemptId": uid("cleanup"),
        "status": "passed" if passed else "failed",
        "requestedAt": clock.iso(),
        "completedAt": clock.iso(),
        "validUntil": (clock.now() + timedelta(milliseconds=VALIDITY_MS)).isoformat(),
        "bootId": clock.boot_id,
        "response": result,
    }
    if not passed:
        attempt["issue"] = {
            "code": "CLEANUP_OUTPUT_FAILED",
            "message": result.get("message") or "출력 종료 응답을 확인하지 못했습니다.",
        }
    cleanup["attempts"].append(attempt)
    ev = engine.evidence(
        session,
        clock,
        "cleanupOutputStopped" if passed else "cleanupOutputFailed",
        "program",
        attemptId=attempt["attemptId"],
        response=result,
    )
    attempt["evidenceId"] = ev["evidenceId"]
    engine.event(
        session,
        clock,
        "cleanupOutputStopped" if passed else "cleanupOutputFailed",
        request_id,
        attemptId=attempt["attemptId"],
        evidenceId=ev["evidenceId"],
    )
    return passed


def require_stop(session, clock):
    attempts = session["cleanup"]["attempts"]
    if not attempts or attempts[-1]["status"] != "passed":
        raise DomainError("CLEANUP_OUTPUT_REQUIRED", "출력 종료 확인을 다시 요청하세요.", 423)
    attempt = attempts[-1]
    if not released(session) and (
        attempt["bootId"] != clock.boot_id
        or clock.now() > datetime.fromisoformat(attempt["validUntil"])
    ):
        raise DomainError(
            "CLEANUP_OUTPUT_EXPIRED", "출력 종료 응답이 만료되었습니다. 재확인하세요.", 423
        )


def apply(session, command, clock, request_id, stop):
    if session.get("workflowVersion") != "2.0":
        raise DomainError(
            "WORKFLOW_VERSION_REQUIRED", "정리·제출은 workflowVersion 2.0에서 사용합니다."
        )
    kind = command["type"]
    if session.get("submission", {}).get("status") == "submitted":
        raise DomainError(
            "ALREADY_SUBMITTED",
            "이미 제출된 결과입니다.",
            sessionId=session["sessionId"],
            resultId=session["sessionId"],
            submittedAt=session["submission"]["submittedAt"],
        )
    if session["phase"] not in PHASES:
        raise DomainError("INVALID_STATE", "측정 완료 이후에 정리·제출할 수 있습니다.")
    cleanup = session["cleanup"]
    if kind == "requestCleanup":
        if released(session):
            raise DomainError(
                "CLEANUP_DEVICE_RELEASED", "전원 차단 확인 후에는 출력을 다시 제어하지 않습니다."
            )
        result = stop()
        session["actuator"] = result
        if not record_stop(session, result, clock, request_id):
            raise DomainError(
                "CLEANUP_OUTPUT_FAILED", "출력 종료에 실패했습니다. 재시도하세요.", 423
            )
        return
    require_stop(session, clock)
    if kind == "setCleanupCheck":
        index = CHECKS.index(command["checkId"])
        check = cleanup["checks"][index]
        if not command["checked"]:
            raise DomainError("CLEANUP_CHECK_IRREVERSIBLE", "정리 확인은 되돌릴 수 없습니다.")
        if check["checked"]:
            return
        if not all(c["checked"] for c in cleanup["checks"][:index]):
            raise DomainError(
                "CLEANUP_CHECK_ORDER", "전원 차단 → 케이블 정리 → 보관 순서로 확인하세요.", 422
            )
        ev = engine.evidence(session, clock, "cleanupCheckConfirmed", "human", checkId=check["id"])
        check.update(checked=True, confirmedAt=ev["recordedAt"], evidenceId=ev["evidenceId"])
        engine.event(
            session,
            clock,
            "cleanupCheckConfirmed",
            request_id,
            checkId=check["id"],
            evidenceId=ev["evidenceId"],
        )
        if index == 0:
            cleanup["deviceReleasedAt"] = ev["recordedAt"]
        if all(c["checked"] for c in cleanup["checks"]):
            session["phase"] = "readyToSubmit"
        return
    if not all(c["checked"] for c in cleanup["checks"]):
        raise DomainError("CLEANUP_INCOMPLETE", "작업자 정리 확인 3개가 필요합니다.", 422)
    accepted = [a for a in session["execution"]["attempts"] if a["status"] == "valid"]
    expected = {
        (c["id"], trial)
        for c in session["procedure"]["execution"]["conditions"]
        for trial in range(1, c["repetitions"] + 1)
    }
    actual = [(a["cursor"]["conditionId"], a["cursor"]["trialIndex"]) for a in accepted]
    evidence_attempts = {
        e.get("attemptId") for e in session["evidence"] if e["action"] == "measurementAccepted"
    }
    if (
        len(actual) != len(expected)
        or set(actual) != expected
        or any(a["attemptId"] not in evidence_attempts for a in accepted)
    ):
        raise DomainError("MEASUREMENTS_INCOMPLETE", "조건별 유효 측정과 근거가 필요합니다.", 422)
    session.update(phase="completed", completedAt=clock.iso())
    session["submission"] = {
        "status": "submitted",
        "submittedAt": clock.iso(),
        "sessionId": session["sessionId"],
        "resultId": session["sessionId"],
    }
    session["resultId"] = session["sessionId"]
    session["submittedAt"] = session["submission"]["submittedAt"]
    engine.event(session, clock, "resultSubmitted", request_id, resultId=session["sessionId"])
