from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    model_validator,
)

Id = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")]
Text = Annotated[str, Field(min_length=1, max_length=10000)]
CheckId = Literal["materials", "device", "powerOff", "wiring", "distance", "communication"]
CURRENT_KIT_VERSION = "1.1.0"
DraftItem = Annotated[str, Field(min_length=1, max_length=500)]
DraftItems = Annotated[list[DraftItem], Field(max_length=50)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class CreateSession(Model):
    requestId: Id
    workflowVersion: Literal["1.0", "2.0"] = "1.0"
    resumePolicyVersion: Literal["1.0", "2.0"] | None = None
    procedureId: Id = "kit-distance"
    procedureVersion: Id = CURRENT_KIT_VERSION
    workProfileId: Literal["kit-distance-v1"] = "kit-distance-v1"
    operatorId: Literal["operator-01"] = "operator-01"
    followProcedureSteps: StrictBool = False


class PreparationCheck(Model):
    type: Literal["setPreparationCheck"]
    checkId: CheckId
    checked: StrictBool


class SimpleCommand(Model):
    type: Literal["completePreparation", "startDeviceCheck", "startExecution", "pause", "cancel"]


class ResumeConfirmation(Model):
    holdId: Id
    cursorId: Id | None
    conditionsConfirmed: StrictBool
    installationConfirmed: StrictBool
    confirmedAt: AwareDatetime


class ResumeCommand(Model):
    type: Literal["resume"]
    confirmation: ResumeConfirmation | None = None


class SampleCommand(Model):
    type: Literal["requestExecutionSample"]
    cursorId: Id


class CleanupCommand(Model):
    type: Literal["requestCleanup", "submitResult"]


class CleanupCheckCommand(Model):
    type: Literal["setCleanupCheck"]
    checkId: Literal["powerOff", "cables", "storage"]
    checked: StrictBool


class CompleteCommand(Model):
    type: Literal["completeExecutionStep"]
    cursorId: Id
    sampleAttemptId: Id


class ConfirmProcedureStep(Model):
    type: Literal["confirmProcedureStep"]
    cursorId: Id
    stepId: Id


class RecoveryCommand(Model):
    type: Literal["requestRecovery"]
    cursorId: Id
    blockedAttemptId: Id
    confirmation: ResumeConfirmation | None = None


class RemeasureCommand(Model):
    type: Literal["requestRecoveryRemeasurement"]
    cursorId: Id
    recoveryId: Id


class ClarifyCommand(Model):
    type: Literal["requestVoiceClarification"]
    cursorId: Id
    utterance: Annotated[str, Field(min_length=1, max_length=200)]


class DismissCommand(Model):
    type: Literal["dismissVoiceClarification"]
    commandId: Id


class ResolveCommand(Model):
    type: Literal["resolveVoiceClarification"]
    commandId: Id
    choice: Literal["repeatGuidance", "remeasure", "doNothing"]


Command = Annotated[
    PreparationCheck
    | CleanupCommand
    | CleanupCheckCommand
    | SimpleCommand
    | ResumeCommand
    | SampleCommand
    | CompleteCommand
    | ConfirmProcedureStep
    | RecoveryCommand
    | RemeasureCommand
    | ClarifyCommand
    | DismissCommand
    | ResolveCommand,
    Field(discriminator="type"),
]


class CommandRequest(Model):
    requestId: Id
    expectedRevision: Annotated[StrictInt, Field(ge=0)]
    command: Command


class SimulationConfig(Model):
    scenario: Literal[
        "normal",
        "disconnected",
        "timeout",
        "stale",
        "outOfRange",
        "error",
        "frozen",
        "invalidUnit",
        "nullValue",
        "futureTimestamp",
    ] = "normal"
    distanceCm: Annotated[float, Field(strict=True, ge=0, le=1000)] = 20.0
    ledFailure: StrictBool = False


class ConfigureSimulation(Model):
    requestId: Id
    config: SimulationConfig


class Condition(Model):
    id: Id
    label: Annotated[str, Field(min_length=1, max_length=100)]
    repetitions: Annotated[StrictInt, Field(ge=1, le=50)] = 3


class ExecutionPolicy(Model):
    conditions: Annotated[list[Condition], Field(min_length=1, max_length=10)]
    distanceMinCm: Annotated[float, Field(strict=True, ge=0, le=1000)]
    distanceMaxCm: Annotated[float, Field(strict=True, ge=0, le=1000)]
    lightMinRaw: Annotated[StrictInt, Field(ge=0, le=4095)] = 1500
    settlingSeconds: Annotated[float, Field(strict=True, ge=0, le=30)] = 0.2
    staleAfterMs: Annotated[StrictInt, Field(ge=100, le=60000)] = 30000
    checkValidityMs: Annotated[StrictInt, Field(ge=100, le=120000)] = 30000

    @model_validator(mode="after")
    def valid_ranges(self):
        if self.distanceMinCm >= self.distanceMaxCm:
            raise ValueError("Distance minimum must be lower than maximum")
        if len({x.id for x in self.conditions}) != len(self.conditions):
            raise ValueError("Condition IDs must be unique")
        return self


class DraftCreate(Model):
    requestId: Id
    title: Annotated[str, Field(min_length=1, max_length=120)]
    confirmedText: Text
    recordingId: Id | None = None
    environmentId: Literal["kit-lab"] = "kit-lab"
    materials: DraftItems = Field(default_factory=list)
    precautions: DraftItems = Field(default_factory=list)
    generationMode: Literal["auto", "rules", "ai"] = "auto"


class DraftStep(Model):
    id: Id
    title: Annotated[str, Field(min_length=1, max_length=120)]
    description: Text
    needsReview: StrictBool = True


class DraftPatch(Model):
    requestId: Id
    expectedRevision: Annotated[StrictInt, Field(ge=0)]
    title: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    steps: Annotated[list[DraftStep], Field(min_length=1, max_length=50)] = Field(
        default_factory=list
    )
    pendingItems: Annotated[list[str], Field(max_length=50)] = Field(default_factory=list)
    execution: ExecutionPolicy | None = None
    materials: DraftItems = Field(default_factory=list)
    precautions: DraftItems = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_steps(self):
        if not self.model_fields_set.intersection(
            {"title", "steps", "pendingItems", "execution", "materials", "precautions"}
        ):
            raise ValueError("At least one draft field must be provided")
        if "title" in self.model_fields_set and self.title is None:
            raise ValueError("Title cannot be null")
        if "execution" in self.model_fields_set and self.execution is None:
            raise ValueError("Execution cannot be null; omit it to keep the current policy")
        if len({s.id for s in self.steps}) != len(self.steps):
            raise ValueError("Step IDs must be unique")
        return self


class ApproveRequest(Model):
    requestId: Id
    expectedRevision: Annotated[StrictInt, Field(ge=0)]
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class VoiceRequest(Model):
    text: Annotated[str, Field(min_length=1, max_length=200)]


class SpeechRequest(Model):
    text: Annotated[str, Field(min_length=1, max_length=300)]


class SimulationTranscript(Model):
    requestId: Id
    recordingId: Id
    text: Text


class TranscriptionRequest(Model):
    requestId: Id
    recordingId: Id


class ReviewRequest(Model):
    requestId: Id
    decision: Literal["approved", "remeasureRequested"]
    comment: Annotated[str, Field(min_length=1, max_length=1000)]
