/** Backend contract helper. Adapt the frontend's phase/provenance types before injecting it. */
export type Phase =
  | 'preparing' | 'awaitingDeviceCheck' | 'readyToExecute' | 'running'
  | 'held' | 'awaitingCleanup' | 'readyToSubmit' | 'completed' | 'cancelled';

export interface Cursor {
  cursorId: string;
  stepId: string;
  conditionId: string;
  trialIndex: number;
}

export interface ProcedureStep {
  id: string;
  title: string;
  description: string;
  requiresMeasurement: boolean;
}

export interface BackendSession {
  sessionId: string;
  operatorId: string;
  revision: number;
  phase: Phase;
  workflowVersion?: '1.0' | '2.0';
  resumePolicyVersion?: '1.0' | '2.0';
  hold?: {
    holdId: string;
    cursorId: string | null;
    allowedCommands: Array<'resume' | 'requestRecovery' | 'cancel'>;
    nextSampleCommand: 'requestExecutionSample' | 'requestRecoveryRemeasurement' | null;
    requiresConfirmation: boolean;
    confirmationValidityMs: number;
    [key: string]: unknown;
  } | null;
  resultId?: string | null;
  submittedAt?: string | null;
  submission?: {
    status: 'not_submitted' | 'submitted';
    resultId: string | null;
    submittedAt: string | null;
    sessionId?: string | null;
  } | null;
  source: 'api';
  dataOrigin: 'simulation' | 'hardware';
  executionMode: 'simulation' | 'hardware';
  procedure: {
    procedureId: string;
    version: string;
    approval: 'approved';
    execution: { provenance: 'approved'; procedureSteps?: ProcedureStep[]; [key: string]: unknown };
    [key: string]: unknown;
  };
  execution?: {
    cursor: Cursor | null;
    procedureStepIndex?: number;
    attempts: Array<{ attemptId: string; status: string; cursor: Cursor; [key: string]: unknown }>;
    [key: string]: unknown;
  };
  [key: string]: unknown;
}

export interface ResumeConfirmation {
  holdId: string;
  cursorId: string | null;
  conditionsConfirmed: boolean;
  installationConfirmed: boolean;
  confirmedAt: string;
}

export type Command =
  | { type: 'setPreparationCheck'; checkId: 'materials' | 'device' | 'powerOff' | 'wiring' | 'distance'; checked: boolean }
  | { type: 'completePreparation' | 'startDeviceCheck' | 'startExecution' | 'pause' | 'cancel' }
  | { type: 'resume'; confirmation?: ResumeConfirmation }
  | { type: 'requestExecutionSample'; cursorId: string }
  | { type: 'confirmProcedureStep'; cursorId: string; stepId: string }
  | { type: 'completeExecutionStep'; cursorId: string; sampleAttemptId: string }
  | { type: 'requestCleanup' | 'submitResult' }
  | { type: 'setCleanupCheck'; checkId: 'powerOff' | 'cables' | 'storage'; checked: true }
  | { type: 'requestRecovery'; cursorId: string; blockedAttemptId: string; confirmation?: ResumeConfirmation }
  | { type: 'requestRecoveryRemeasurement'; cursorId: string; recoveryId: string }
  | { type: 'requestVoiceClarification'; cursorId: string; utterance: string }
  | { type: 'dismissVoiceClarification'; commandId: string }
  | { type: 'resolveVoiceClarification'; commandId: string; choice: 'repeatGuidance' | 'remeasure' | 'doNothing' };

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly session?: BackendSession,
  ) {
    super(message);
  }
}

export class HandsOnApi {
  constructor(
    private readonly baseUrl: string,
    private readonly token: string,
    private readonly onSubscriptionError: (error: unknown) => void = () => {},
  ) {}

  private async request<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 10000);
    try {
      const response = await fetch(`${this.baseUrl.replace(/\/$/, '')}/api/v1${path}`, {
        method,
        headers: { Authorization: `Bearer ${this.token}`, 'Content-Type': 'application/json' },
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: controller.signal,
      });
      const data = await response.json();
      if (!response.ok) {
        throw new ApiError(response.status, data.error?.code ?? 'HTTP_ERROR',
          data.error?.message ?? '서버 요청에 실패했습니다.', data.session);
      }
      return data as T;
    } finally {
      clearTimeout(timeout);
    }
  }

  createSession(input: {
    requestId: string;
    workflowVersion?: '1.0' | '2.0';
    resumePolicyVersion?: '1.0' | '2.0';
    followProcedureSteps?: boolean;
    operatorId: 'operator-01';
    procedure: { procedureId: string; version: string };
  }): Promise<BackendSession> {
    return this.request('/sessions', 'POST', {
      requestId: input.requestId, operatorId: input.operatorId,
      ...(input.workflowVersion ? { workflowVersion: input.workflowVersion } : {}),
      ...(input.resumePolicyVersion ? { resumePolicyVersion: input.resumePolicyVersion } : {}),
      ...(input.followProcedureSteps !== undefined ? { followProcedureSteps: input.followProcedureSteps } : {}),
      procedureId: input.procedure.procedureId, procedureVersion: input.procedure.version,
      workProfileId: 'kit-distance-v1',
    });
  }

  getSession(sessionId: string): Promise<BackendSession> {
    return this.request(`/sessions/${encodeURIComponent(sessionId)}`);
  }

  executeCommand(sessionId: string, command: Command,
    context: { requestId: string; expectedRevision: number }): Promise<BackendSession> {
    return this.request(`/sessions/${encodeURIComponent(sessionId)}/commands`, 'POST', { ...context, command });
  }

  subscribe(sessionId: string, listener: (session: BackendSession) => void): () => void {
    let active = true;
    let revision = -1;
    let heartbeatAt = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      try {
        const session = await this.getSession(sessionId);
        if (!active) return;
        if (session.revision !== revision) {
          revision = session.revision;
          listener(session);
        }
        if (active && !['completed', 'cancelled'].includes(session.phase) && Date.now() - heartbeatAt >= 15000) {
          await this.request(`/sessions/${encodeURIComponent(sessionId)}/heartbeat`, 'POST');
          heartbeatAt = Date.now();
        }
      } catch (error) {
        if (active) this.onSubscriptionError(error);
      } finally {
        if (active) timer = setTimeout(poll, 500);
      }
    };
    void poll();
    return () => {
      active = false;
      if (timer !== undefined) clearTimeout(timer);
    };
  }
}
