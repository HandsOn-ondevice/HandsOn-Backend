# 앱·장치 연동 계약 v1

Base URL: `http://<서버 LAN IP>:8080/api/v1`. 서버 실행 모드는 `simulation`(기본값) 또는 `hardware`이며 `/system/health`에서 확인합니다. `/docs`에서 요청 스키마를 확인할 수 있습니다. 이 문서는 백엔드의 HTTP·WebSocket 계약을 설명합니다.

## 프론트엔드에서 연결할 경계

| 프론트엔드 기능 | 서버 API |
|---|---|
| 환경 선택 | `GET /environments` |
| 연구생·숙련자 홈 | `GET /home/student`, `GET /home/expert` |
| 승인 절차 | `GET /procedures`, `GET /procedures/{id}?version=1.1.0` |
| 세션 생성 | `POST /sessions` |
| 세션 조회 | `GET /sessions/{id}` |
| 세션 명령 | `POST /sessions/{id}/commands` |
| 구독 | HTTP polling 또는 `/ws/v1/sessions/{id}` |
| 텍스트 명령 후보 해석 | `POST /sessions/{id}/voice/interpret` |
| 음성 녹음 해석 | `POST /sessions/{id}/voice/audio` |
| 결과·이력 | `GET /results/{sessionId}`, `GET /sessions/{id}/history` |
| 기록 내보내기 | `GET /sessions/{id}/export?format=json` 또는 `csv` |
| 숙련자 결과 검토 | `POST /results/{sessionId}/reviews` |
| 녹음·STT | `POST /recordings`, `POST /transcriptions`, `GET /transcriptions/{id}` |
| 초안·승인 | `POST /procedures/drafts`, `GET/PATCH /procedures/{id}/draft`, `POST /procedures/{id}/approve` |

환경 ID는 **`kit-lab`**, 작업 프로필 ID는 **`kit-distance-v1`**, 기본 절차 ID는 **`kit-distance`**입니다. 프론트엔드의 `demo-embedded-iot`, `demo-session-led-m03`, `LED-M03`, `bh1750` 등을 실제 키트 ID로 바꿔야 합니다. 모의 조도·전압·전류 카드도 그대로 남기지 말고 거리·cm를 표시합니다.

`contracts/handson-client.ts`는 독립적인 HTTP·polling 클라이언트 예제입니다. 기존 `WorkflowRepository` 타입과 완전히 같은 타입인 척하지 않습니다. 아래 차이를 화면 담당과 확장·매핑한 뒤 사용합니다.

## 기존 앱 타입과 달라지는 부분

- `phase`: `preparing | awaitingDeviceCheck | readyToExecute | running | held | awaitingCleanup | readyToSubmit | completed | cancelled`. awaitingCleanup/readyToSubmit은 workflowVersion 2.0 세션에서만 사용합니다. 기존 앱의 4개 상태만으로 보류·완료·취소를 표현하지 않습니다.
- `procedure.execution.provenance`: **`approved`**. 현재 앱의 `'mock-draft'` 고정을 확장해야 합니다.
- `dataOrigin: simulation`과 `executionMode: simulation`을 앱에 표시합니다. `source: api`는 실측 표시가 아닙니다.
- `procedure.deviceId=kit-circuit-01`은 실험 대상이고, `procedure.deviceCheck.deviceId=orange-pi-01`은 게이트웨이입니다.
- 현재 앱이 가진 전체 `ProcedureSnapshot` 대신 **ID·승인 버전**으로 서버에 요청합니다. 서버가 저장된 원본을 조회합니다.
- 새 이벤트·근거(action/type)는 완료·보류·재시작·장치 적용·검토 등으로 확장되어 있습니다.
- 복구 점검 성공 후 `execution.needsRemeasurement=true`입니다. `recoveryCheck` 측정은 회차 완료 근거가 아닙니다.
- API 조회가 정상이어도 `pendingJob`·센서 오류·`holdReason`을 함께 처리합니다.

## 세션 생성과 명령

```json
{
  "requestId": "create-session-001",
  "operatorId": "operator-01",
  "procedureId": "kit-distance",
  "procedureVersion": "1.1.0",
  "workProfileId": "kit-distance-v1"
}
```

세션 생성 성공은 `201`과 세션 스냅샷입니다. 한 회로에 미종료 세션이 있으면 `409 DEVICE_BUSY`와 해당 ID를 반환합니다. 준비 단계는 센서 오류여도 생성·진행할 수 있습니다. 실제 측정 시작은 점검 통과가 필요합니다.

```json
{
  "requestId": "command-001",
  "expectedRevision": 0,
  "command": {"type": "setPreparationCheck", "checkId": "materials", "checked": true}
}
```

`materials`, `device`, `powerOff`, `wiring`, `distance`는 사람 확인입니다. `communication`은 서버 점검 결과만 바꿀 수 있습니다. 전부 체크한 뒤 `completePreparation`, `startDeviceCheck` 순서로 요청합니다. 점검 접수는 **checking인 상태를 먼저 반환**하며 polling·WebSocket으로 최종 응답을 받습니다.

명령 목록:

| type | 추가 필드·조건 |
|---|---|
| `setPreparationCheck` | `checkId`, boolean `checked`; preparing에서만 |
| `completePreparation` | 사람 확인 5개 |
| `startDeviceCheck` | 준비 완료; 이전 점검 효력을 즉시 초기화 |
| `startExecution` | 유효 기간 내 점검 통과 + 현재 센서 재검사 |
| `requestExecutionSample` | 현재 `cursorId`; 서버가 안정화 시간 후 새 측정 |
| `confirmProcedureStep` | 현재 `cursorId`, 순서상 현재 `stepId`. 측정이 필요한 단계에는 현재 회차의 유효 측정이 필요합니다. |
| `completeExecutionStep` | 현재 `cursorId`, 최신 ready 상태 `sampleAttemptId`. 절차 단계가 있는 경우 모두 확인한 후 호출합니다. |
| `pause` / `resume` / `cancel` | 동일 commands 경로 사용; 별도 pause/resume 경로 없음 |
| `requestRecovery` | 현재 `cursorId`, 실패한 `blockedAttemptId` |
| `requestRecoveryRemeasurement` | 현재 `cursorId`, recovered 상태 `recoveryId` |
| `requestVoiceClarification` | 현재 `cursorId`, 1~200자 `utterance` |
| `resolveVoiceClarification` | `commandId`, `choice: repeatGuidance | remeasure | doNothing` |
| `dismissVoiceClarification` | 현재 `commandId` |
| `requestCleanup` | 2.0 정리 단계의 출력 종료 재시도 |
| `setCleanupCheck` | 2.0 정리 단계, checkId: powerOff/cables/storage, checked: true |
| `submitResult` | 2.0 정리 확인 완료 후 결과 제출·공개 |

`resume`은 새 센서 점검을 하고 예전 측정을 완료 근거로 사용하지 않습니다. 일반 일시정지 뒤에는 새 `requestExecutionSample`, 복구 점검 뒤에는 `requestRecoveryRemeasurement`를 요청합니다. 모든 명령은 최신 revision으로 보내야 합니다.

### 승인 절차의 단계별 실행

`POST /sessions`에서 `followProcedureSteps: true`를 보내면 숙련자가 승인한 사용자 절차의 단계가 `procedure.execution.procedureSteps`에 포함됩니다. 각 단계에는 `id`, `title`, `description`, `requiresMeasurement`가 있습니다. 서버는 단계 제목·설명으로 측정 필요 여부를 분류합니다. 기본 키트 절차와 옵션을 생략한 세션은 회차 단위로 진행합니다.

`session.execution.procedureStepIndex`는 현재 회차에서 확인할 단계의 0부터 시작하는 인덱스입니다. 단계 확인은 `procedureStepConfirmed`로 기록되며, 다음 회차가 시작되면 인덱스가 0으로 초기화됩니다. 순서가 다른 단계는 `409 PROCEDURE_STEP_CONFLICT`, 유효한 회차 측정이 없는 단계는 `409 REMEASUREMENT_REQUIRED`, 단계 확인을 마치기 전의 회차 확정은 `422 PROCEDURE_STEPS_INCOMPLETE`를 반환합니다.

음성 완료 발화는 현재 확인할 단계가 있으면 `confirmProcedureStep` 후보가 될 수 있습니다. 작업자는 후보 확인 후 최신 revision으로 명령을 보냅니다.

## 오류와 재전송 규칙

상태 변경 요청의 `requestId`는 사용자 동작마다 새로 만들고, **응답 유실로 같은 요청을 재전송할 때 유지**합니다. 세션·명령 API의 선택적 `Idempotency-Key`는 본문 ID와 같아야 합니다. 녹음 업로드는 본문 JSON이 없으므로 헤더가 필수입니다.

- 같은 actor·ID·내용은 저장된 **원래 HTTP 상태·스냅샷**을 반환합니다. `X-Idempotent-Replay: true`입니다. 현재 상태는 별도 GET으로 동기화합니다.
- 같은 ID·다른 경로/내용은 `409 REQUEST_CONFLICT`입니다.
- 새 요청의 revision이 오래되면 `409 REVISION_CONFLICT`입니다. GET 후 사람이 요청을 다시 결정할 때 새 ID를 만듭니다.
- 동일 명령 ID는 DB 재시작 후에도 재적용되지 않습니다. 현재 자동 만료 정책은 없습니다.
- 규칙 거절도 감사 이벤트로 저장되어 revision이 증가할 수 있습니다. 오류 응답의 `session` 또는 GET으로 동기화합니다.
- `423`은 센서·장치·점검 기준에 따른 차단입니다. `422`는 입력 오류 또는 명확화/검토 필요, `503`은 저장소·STT·TTS 준비 실패입니다.
- DB 트랜잭션 실패 시 성공으로 응답하지 않습니다. 장치 적용 실패도 완료·취소 확정을 막습니다. 단, 2.0 마지막 측정 이후 출력 종료 실패는 확정 측정을 보존하고 awaitingCleanup에서 출력 종료만 재시도합니다.

오류 형식:

```json
{
  "error": {
    "code": "SENSOR_STALE",
    "message": "측정값이 오래되었습니다.",
    "retryable": true,
    "requestId": "command-001",
    "details": {}
  }
}
```

## polling과 WebSocket

polling은 `GET /sessions/{id}`를 0.5초 정도 간격으로 조회하고 revision이 바뀌면 화면을 갱신합니다. 화면에서 떠나면 구독을 해제합니다. 기본 heartbeat 만료는 **60초**이며, 작업자 앱은 활성 세션에 `POST /sessions/{id}/heartbeat`를 15초마다 보내거나 WS 메시지 `{"type":"heartbeat"}`를 보냅니다. HTTP GET만으로 연결 생존을 갱신하지 않습니다. 개발 시 `HANDSON_HEARTBEAT_TIMEOUT=0`으로 이 정책을 끌 수 있습니다.

WebSocket URL은 **`ws://<server>:8080/ws/v1/sessions/{id}`**입니다. 연결 후 10초 내 첫 프레임:

```json
{"token":"demo-operator-token","lastEventSequence":0}
```

Authorization 헤더를 사용할 수 있는 클라이언트도 첫 프레임으로 sequence를 보냅니다. 토큰을 URL query에 넣지 않습니다. 서버는 누락 이벤트를 `eventType: session.event`, 최신 스냅샷을 `eventType: session.state`로 보냅니다. 이벤트 sequence는 세션별 1부터 증가하며 DB에 저장됩니다. 잘못된 큰 sequence에는 `resync.required`와 스냅샷을 보냅니다. 현재 이력 자동 만료는 없습니다. 연결이 끊기면 마지막 sequence로 재연결합니다.

## 음성·초안 경계

`voice/interpret`에는 `{"text":"완료했어"}`처럼 이미 확보한 텍스트를 보냅니다. 기본값은 제한된 문장 매칭 fixture이며 STT·LLM이 아닙니다. `HANDSON_AGENT_URL`을 주면 같은 보드의 온디바이스 명령 해석 에이전트(HandsOn-AI `agent_service`, 기본 `http://127.0.0.1:8767`)에 발화와 현재 세션 스냅샷을 보내 해석합니다. 이때 응답은 `dataOrigin: onDeviceAgent`, `agent.kind`·`agent.source`, 에이전트 안내문 `speechText`를 함께 담습니다. 에이전트가 꺼져 있거나 실패하면 fixture 규칙으로 돌아가고 `agentFallback`에 사유를 남깁니다. 에이전트도 실행하지 않는 제안만 돌려주며, `command`는 지금처럼 서버가 현재 커서·최신 측정으로 만듭니다. 에이전트 주소는 루프백(127.0.0.1, localhost)만 허용합니다. 반환된 `command`가 있더라도 아직 실행되지 않았습니다. 사람 확인 후 `expectedRevision`·새 request ID와 함께 동일 commands API로 보냅니다. 센서 검증을 우회하지 않습니다. 부정·모호한 문장에는 clarification을 반환합니다.

`voice/audio`는 연구생(operator)이 휴대폰 마이크로 짧게 녹음한 명령을 multipart `file`(WAV·M4A·WebM, 2MiB 이하)로 보냅니다. 보드 STT로 글자로 바꾼 뒤 `voice/interpret`와 같은 방식으로 해석하며, 응답도 같은 형식에 인식한 문장 `transcript`(`text`, `dataOrigin: onDeviceStt`, `durationSec`)를 더합니다. 녹음은 저장하지 않고 아무것도 실행하지 않습니다. 확인 후 반환된 `command`를 commands API로 보냅니다. `HANDSON_STT_URL`이 없으면 `503 STT_NOT_CONNECTED`, STT가 꺼져 있거나 바쁘면 `503 STT_UNAVAILABLE`, 말소리가 없으면 `422 NO_SPEECH`, 인식 문장이 200자를 넘으면 `422 VOICE_TOO_LONG`입니다.

`/speech`는 `{"text":"..."}`(1~300자)를 받아 보드 TTS(마음AI 배포 한국어 VITS, HandsOn-AI 음성 서비스)로 만든 안내 음성을 `audio/wav`(모노 16비트, 22.05kHz)로 돌려줍니다. 연구생·숙련자 모두 호출할 수 있고 저장하지 않습니다. `HANDSON_TTS_URL`이 없으면 `503 TTS_NOT_CONNECTED`, TTS가 꺼져 있거나 바쁘면 `503 TTS_UNAVAILABLE`(retryable)이며 앱은 자막으로 안내합니다.

녹음은 `/recordings`로 multipart `file`을 올립니다. 파일 ID·sha256을 저장하고 원본은 인증된 `/recordings/{id}/audio`로 받습니다. `HANDSON_STT_URL`을 주면 `/transcriptions`가 저장된 녹음을 같은 보드의 STT 서비스(HandsOn-AI `agent_service/stt_service.py`, 기본 `http://127.0.0.1:8768`, 마음AI 배포 SenseVoice·VAD 모델)로 보내 실제 전사문을 돌려줍니다. 이때 응답은 `dataOrigin: onDeviceStt`, `provider`, `model`, `durationSec`, 구간별 `segments`를 담고 `status`는 `completed`입니다. 같은 requestId로 다시 요청하면 저장된 결과를 그대로 돌려주며 STT를 다시 실행하지 않습니다. 같은 requestId가 처리 중일 때 들어온 요청은 그 작업이 끝나기를 기다려 같은 결과를 받습니다(대기 시간을 넘기면 `409 STT_IN_PROGRESS`, retryable). STT 응답 형식이 잘못되면(`text`가 비었거나 문자열이 아닌 경우 등) `503 STT_UNAVAILABLE`입니다. STT 서비스가 꺼져 있거나 바쁘면 `503 STT_UNAVAILABLE`(retryable, 저장하지 않으므로 같은 requestId로 재시도 가능)이고, 말소리가 없거나 형식을 읽을 수 없으면 STT 서비스의 코드(`NO_SPEECH`, `DECODER_MISSING` 등)를 저장된 오류로 돌려줍니다. M4A·WebM은 보드에 PyAV 또는 ffmpeg가 있어야 합니다. `HANDSON_STT_URL`이 없으면 STT는 미연결입니다. 개발 시험을 하려면 숙련자 권한으로 `/simulation/transcripts`에 `{requestId, recordingId, text}`를 등록하고, `/transcriptions`에 `{requestId, recordingId}`를 요청합니다. 결과는 fixture 텍스트이며 실제 인식으로 표시하지 않습니다.

초안 생성은 `{requestId,title,confirmedText,recordingId?}`를 받습니다. `HANDSON_AGENT_URL`이 설정돼 있으면 같은 보드의 명령 해석 에이전트(`POST /v1/agent/draft`, 규칙 기반 `onDevice-rules-v1`)에 확정 전사문을 보내 단계와 실행 기준 제안(거리 범위·조도 하한·반복·안정화)을 받습니다. 받은 단계는 모두 `needsReview: true`로 두고, 기준값은 `ExecutionPolicy`로 검증한 뒤 넣으며, 찾은 기준값·기본값 안내를 pendingItems에 남깁니다. 준비물·주의사항은 에이전트가 아니라 아래 명시 목록 규칙이 정합니다. 에이전트가 꺼져 있거나 응답이 잘못되면 기존 검토 템플릿(전사문 한 단계)으로 만들며, 출처는 `stepExtraction.source`(`onDeviceAgent`/`backend`)에 남깁니다. 모의 초안은 입력 설명을 보존하고 needsReview·pendingItems를 남깁니다. 검토 PATCH에서 단계 검토와 실행 기준을 입력하고 pendingItems를 비운 뒤 승인합니다. 승인할 때마다 새 불변 버전이 생기며 진행 중 세션에는 기존 버전이 유지됩니다. 결과 재측정 요청 검토도 기존 완료 세션을 다시 열거나 과거 측정을 지우지 않습니다. 필요하면 새 세션을 만듭니다.

## 하드웨어 모드와 출처

- `/system/health`, `/devices`, `/environments`, `/work-profiles`, 새 세션은 실제 설정한 모드를 표시합니다.
- 새 세션의 이벤트·근거·측정 보고서와 JSON/CSV 결과는 해당 기록의 출처를 유지합니다. 현재 서버 모드로 과거 기록을 재분류하지 않습니다.
- hardware의 `/simulation` POST는 `409 SIMULATION_DISABLED`입니다. GET의 `enabled=false`로 비활성 상태를 알립니다.
- 모드가 다른 과거 세션을 실행하려 하면 `409 EXECUTION_MODE_MISMATCH`입니다. 원래 모드에서 이어가거나 취소하고 새 세션을 만듭니다. 정리를 위한 pause/cancel은 허용합니다.
- 센서는 `distance-01`의 distance(cm), `light-01`의 lightRaw(adc)·voltage(V)입니다. 조도는 lux가 아닙니다.
- health의 `components.sensor`는 마지막 읽기 기준이며 `lastSensorCheckAt`과 함께 확인합니다. hardware:not_checked / hardware:ready / hardware:error를 사용합니다. health 자체는 센서를 읽지 않으며 ready는 시연 조건 판정 결과가 아닙니다.
- health의 `components.intent`는 Agent 어댑터가 초기화되면 `onDeviceAgent`, 그 외에는 `simulated:simulation-rules-v1`입니다. `components.stt`는 STT 어댑터가 초기화되면 `onDeviceStt`, 그 외에는 `not_connected`입니다. 두 값은 설정된 처리 경로를 표시하며 서비스의 현재 응답 성공을 보장하지 않습니다. health 조회는 Agent·STT에 네트워크 요청을 보내지 않습니다.
- `hardwareVerified=false`는 실물 관찰을 자동 기록하지 않는 호환 필드입니다. `hardwareVerification=manual-verification-not-tracked-by-api`와 수동 검증 기록을 함께 봅니다.
- 실제 장치가 연결돼도 음성·STT·초안 fixture는 simulation입니다. 초기 승인 절차의 simulation 표시는 템플릿 출처이며 측정값 출처와 별개입니다.

설치·권한은 `deployment.md`, 팀 전달 요약은 `hardware-handoff.md`를 참고하세요.

신규 기본 거리 절차는 `kit-distance@1.1.0`, 측정 유효시간은 `staleAfterMs=30000`입니다. 기존 `1.0.0`과 생성된 세션의 5초 기준은 유지합니다. 새 세션에서 새 승인 버전을 선택해야 하며 AI HTTP 타임아웃은 별도입니다. `measurement-freshness.md`를 참고하세요.

## API-10 정리·제출 (workflowVersion 2.0)

세션 생성에 `workflowVersion:"2.0"`을 명시하면 마지막 회차에서 `awaitingCleanup`으로 전환하고, `requestCleanup`·`setCleanupCheck`·`submitResult`로 정리 근거를 저장한 뒤 제출 시 결과를 공개합니다. `readyToSubmit`은 필수 확인 완료 상태입니다. 생략 시 기존 1.0 흐름을 유지합니다. 명령·응답·공개 조건·멱등성·복귀 계약은 [cleanup-submission.md](cleanup-submission.md)를 참고하세요.

## API-09 일시정지·재개 (resumePolicyVersion 2.0)

세션 생성에 `resumePolicyVersion:"2.0"`을 명시하면 resume·requestRecovery에서 현재 holdId·cursorId와 연결된 작업자 confirmation을 검증·기록합니다. resume는 요청 안에서 센서를 재점검하며, 실패 시도가 없는 자동 보류에서도 사용할 수 있습니다. 생략은 기존 1.0입니다. workflowVersion과 독립적으로 선택하며 자세한 경로·확인·오류·멱등성은 [pause-resume.md](pause-resume.md)를 참고하세요.

## AI 경로 점검과 전용 초안 생성

준비물 추출과 완전한 AI 초안 생성을 구분합니다. generationMode=ai는 전용 생성기 미연결 시 DRAFT_NOT_CONNECTED이고, 설정한 생성기의 응답 오류는 DRAFT_UNAVAILABLE입니다. 규칙·AI 생성 여부는 generation과 generator를 확인합니다. 명령 제안·재측정·TTS binary 응답과 아직 AI 측 구현이 필요한 계약은 [ai-integration-audit.md](ai-integration-audit.md)에 정리했습니다.

## 초안 준비물·주의사항 보존

POST /procedures/drafts는 선택적인 materials/precautions 배열을 받고, 생략 시 원문에 명시된 목록을 규칙으로 추출합니다. PATCH /procedures/{id}/draft는 두 배열을 포함한 부분 수정을 지원하며 생략한 항목을 보존합니다. 승인 시 materials→materials/equipment 및 precautions를 같은 값으로 복사합니다. 실제 AI 호출로 표시하지 않으며 기존 기록을 자동 변경하지 않습니다. 요청 예시와 TEST4 보완 절차는 [draft-content.md](draft-content.md)를 참고하세요.

## 새 실험 절차 선택과 기존 세션 버전

연구생 홈 approvedProcedures와 GET /procedures는 공통 최신 승인 버전 선택 함수를 사용하며 절차 ID별 한 건만 반환합니다. kit-distance는 1.1.0을 선택합니다. 기존 세션의 procedure 스냅샷과 ongoingSession.procedureVersion은 바꾸지 않으므로 1.0.0 세션 이어하기와 명시적 과거 버전 조회는 유지됩니다.
