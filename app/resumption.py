"""Session-bound human confirmation and inline device checks for resume policy 2.0."""

from datetime import datetime

from app import engine
from app.adapters import uid
from app.errors import DomainError

CONFIRMATION_VALIDITY_MS = 30000
FUTURE_SKEW_MS = 5000


def strict(session):
    return session.get("resumePolicyVersion", "1.0") == "2.0"


def action(session):
    if session["phase"] != "held":
        return None
    # USER_PAUSED and process/client interruption use inline resume. Other holds use
    # recovery only when there really is a failed sample tied to the current cursor.
    reason = (session.get("holdReason") or {}).get("code")
    if reason in {"USER_PAUSED", "SERVICE_RESTARTED", "SERVICE_STOPPED", "CLIENT_DISCONNECTED"}:
        return "resume"
    old = engine.latest_attempt(session)
    return "requestRecovery" if old and old["status"] in {"held", "error"} else "resume"


def record_hold(session, clock, request_id):
    cursor = (session.get("execution") or {}).get("cursor")
    session["hold"] = {
        "holdId": uid("hold"),
        "reasonCode": session["holdReason"]["code"],
        "heldAt": clock.iso(),
        "bootId": clock.boot_id,
        "cursorId": cursor["cursorId"] if cursor else None,
        "allowedCommands": [action(session), "cancel"],
        "nextSampleCommand": (
            "requestRecoveryRemeasurement"
            if action(session) == "requestRecovery"
            else "requestExecutionSample"
            if cursor
            else None
        ),
        "requiresConfirmation": strict(session),
        "confirmationValidityMs": CONFIRMATION_VALIDITY_MS,
        "resolvedAt": None,
    }
    engine.event(
        session,
        clock,
        "sessionHeld",
        request_id,
        issue=session["holdReason"],
        holdId=session["hold"]["holdId"],
    )


def confirm(session, command, clock, request_id):
    """Reject before device access; accepted human input remains even if the check fails."""
    if not strict(session):
        return None
    if action(session) != command["type"]:
        raise DomainError(
            "HOLD_ACTION_NOT_ALLOWED",
            "현재 보류 사유에 맞는 재개·복구 명령을 사용하세요.",
            allowedCommands=(session.get("hold") or {}).get("allowedCommands", ["cancel"]),
        )
    confirmation = command.get("confirmation")
    if not confirmation:
        raise DomainError(
            "RESUME_CONFIRMATION_REQUIRED", "실험 조건과 설치 상태를 확인하세요.", 422
        )
    hold = session.get("hold") or {}
    cursor = (session.get("execution") or {}).get("cursor")
    cursor_id = cursor["cursorId"] if cursor else None
    if confirmation["holdId"] != hold.get("holdId") or confirmation["cursorId"] != cursor_id:
        raise DomainError("RESUME_CONFIRMATION_MISMATCH", "현재 보류·회차에 대한 확인이 아닙니다.")
    if not confirmation["conditionsConfirmed"] or not confirmation["installationConfirmed"]:
        raise DomainError("RESUME_CONFIRMATION_REQUIRED", "두 작업자 확인이 모두 필요합니다.", 422)
    confirmed = datetime.fromisoformat(confirmation["confirmedAt"].replace("Z", "+00:00"))
    age = (clock.now() - confirmed).total_seconds() * 1000
    if age > CONFIRMATION_VALIDITY_MS or age < -FUTURE_SKEW_MS:
        raise DomainError(
            "RESUME_CONFIRMATION_EXPIRED", "작업자 확인 시각이 만료됐거나 잘못됐습니다.", 423
        )
    ev = engine.evidence(
        session,
        clock,
        "resumeConfirmed",
        "human",
        holdId=hold["holdId"],
        cursorId=cursor_id,
        command=command["type"],
        confirmation=confirmation,
    )
    engine.event(
        session,
        clock,
        "resumeConfirmed",
        request_id,
        holdId=hold["holdId"],
        evidenceId=ev["evidenceId"],
    )
    return ev["evidenceId"]


def check(session, report, issue, clock, request_id, confirmation_id):
    if not strict(session):
        return
    attempt = {
        "checkId": uid("resume-check"),
        "holdId": session["hold"]["holdId"],
        "cursorId": session["hold"]["cursorId"],
        "checkedAt": clock.iso(),
        "status": "failed" if issue else "passed",
        "confirmationEvidenceId": confirmation_id,
        "report": report,
        "issue": issue,
    }
    session.setdefault("resumeChecks", []).append(attempt)
    ev = engine.evidence(session, clock, "resumeDeviceChecked", "sensor", **attempt)
    engine.event(
        session,
        clock,
        "resumeDeviceChecked",
        request_id,
        checkId=attempt["checkId"],
        holdId=attempt["holdId"],
        evidenceId=ev["evidenceId"],
    )


def resolved(session, clock):
    if session.get("hold"):
        session["hold"]["resolvedAt"] = clock.iso()


def preserve_confirmation(before, attempted):
    """Keep the audit trail when actuator failure rolls back a proposed transition."""
    if not strict(attempted):
        return
    actions = {"resumeConfirmed", "resumeDeviceChecked"}
    before["evidence"].extend(
        e for e in attempted["evidence"][len(before["evidence"]) :] if e["action"] in actions
    )
    before["resumeChecks"] = attempted.get("resumeChecks", [])
    events = [e for e in attempted["events"][len(before["events"]) :] if e["type"] in actions]
    for item in events:
        before["events"].append({**item, "eventSequence": len(before["events"]) + 1})
