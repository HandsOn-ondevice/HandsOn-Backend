from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class Output(BaseModel):
    model_config = ConfigDict(extra="allow")


class Cursor(Output):
    cursorId: str
    stepId: str
    conditionId: str
    trialIndex: int


class Reading(Output):
    metricId: str
    value: float | None
    unit: str
    observedAt: str
    source: Literal["api"]
    dataOrigin: Literal["simulation", "hardware"]
    sampleSequence: int
    bootId: str


class Diagnostic(Output):
    sensorId: str
    status: Literal["passed", "disconnected", "timeout", "error", "stale"]
    checkedAt: str
    readings: list[Reading]


class DeviceReport(Output):
    deviceId: str
    source: Literal["api"]
    dataOrigin: Literal["simulation", "hardware"]
    connection: Literal["connected", "disconnected", "error"]
    checkedAt: str
    sensors: list[Diagnostic]


class PreparationResult(Output):
    id: str
    checked: bool
    confirmedAt: str | None
    evidenceId: str | None


class Event(Output):
    eventId: str
    eventSequence: int
    sessionId: str
    type: str
    requestId: str
    occurredAt: str
    source: Literal["api"]
    dataOrigin: Literal["simulation", "hardware"]


class Procedure(Output):
    procedureId: str
    version: str
    approval: Literal["approved"]
    title: str
    deviceId: str
    gatewayId: str
    preparation: list[dict[str, Any]]
    deviceCheck: dict[str, Any]
    execution: dict[str, Any]
    dataOrigin: Literal["simulation", "hardware"]


class CleanupAttempt(Output):
    attemptId: str
    status: Literal["passed", "failed"]
    requestedAt: str
    completedAt: str
    validUntil: str
    bootId: str
    response: dict[str, Any]
    evidenceId: str
    issue: dict[str, Any] | None = None


class CleanupState(Output):
    attempts: list[CleanupAttempt]
    checks: list[PreparationResult]
    deviceReleasedAt: str | None


class Submission(Output):
    status: Literal["not_submitted", "submitted"]
    submittedAt: str | None
    resultId: str | None
    sessionId: str | None = None


class Session(Output):
    sessionId: str
    operatorId: str
    source: Literal["api"]
    dataOrigin: Literal["simulation", "hardware"]
    executionMode: Literal["simulation", "hardware"]
    schemaVersion: str
    procedure: Procedure
    phase: Literal[
        "preparing",
        "awaitingDeviceCheck",
        "readyToExecute",
        "running",
        "held",
        "awaitingCleanup",
        "readyToSubmit",
        "completed",
        "cancelled",
    ]
    revision: int
    createdAt: str
    updatedAt: str
    checks: list[PreparationResult]
    evidence: list[dict[str, Any]]
    events: list[Event]
    deviceChecks: list[dict[str, Any]]
    pendingJob: dict[str, Any] | None
    holdReason: dict[str, Any] | None
    workflowVersion: Literal["1.0", "2.0"] = "1.0"
    cleanup: CleanupState | None = None
    submission: Submission | None = None
    measurementCompletedAt: str | None = None
    submittedAt: str | None = None
    resultId: str | None = None
