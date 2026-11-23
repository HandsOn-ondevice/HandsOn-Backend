# API-09 · 일시정지·재개 계약

대응: 프론트 `api-09-edge-server-contract-discussion.md`, HandsOn-Frontend #41·PR #58. API-10 정리·제출과 독립적인 재개 계약입니다.

## 선택한 방식과 호환성

장치 재점검은 **resume 요청 안에서 동기적으로 실행**합니다. 별도 사전 점검 토큰·유효시간을 관리하지 않습니다. GET /sensors/latest는 상태 참고용이며 재개 승인 근거로 재사용하지 않습니다. 실제 resume 시 센서를 다시 읽고 검사합니다.

새 프론트는 POST /sessions에 `resumePolicyVersion:"2.0"`을 명시하세요. 생략·null은 기존 1.0입니다. API-10의 workflowVersion과 별개이므로 다음처럼 두 계약을 함께 선택할 수 있습니다.

```json
{"requestId":"create-01","workflowVersion":"2.0","resumePolicyVersion":"2.0","procedureId":"kit-distance","procedureVersion":"1.1.0"}
```

기존 DB의 세션이나 버전을 생략한 앱은 기존 resume/복구 요청을 유지합니다. workflowVersion 2.0만 선택해도 재개 확인을 자동 강제하지 않습니다. 앱의 확인 입력·파서가 준비된 뒤 resumePolicyVersion 2.0을 선택해야 합니다. 과거 세션을 강제 업그레이드하지 않습니다.

## 보류 기록과 허용 명령

pause는 기존과 같은 명령이며 실행 중인 세션을 held로 바꾸고 출력 정지를 요청합니다. 측정·복구 이력과 현재 커서는 유지하고, 아직 확정되지 않은 측정은 held로 만들어 재개 후 재사용하지 않습니다.

보류마다 `hold`를 기록합니다. holdId, heldAt, reasonCode, bootId, cursorId, allowedCommands, nextSampleCommand, requiresConfirmation, confirmationValidityMs, resolvedAt을 제공합니다. 앱은 held에서 **hold.allowedCommands와 nextSampleCommand를 우선** 사용합니다. reasonCode 문자열만으로 경로를 고정하지 않습니다. legacy 세션의 allowedCommands는 권장 경로이며 2.0에서 명령 제한을 강제합니다.

| 보류 종류 | 2.0의 재개/복구 명령 | 복귀 및 다음 측정 |
| --- | --- | --- |
| USER_PAUSED | 확인을 포함한 resume | S10/S11 → 같은 커서, requestExecutionSample |
| 센서 오류 + 현재 커서의 held/error 측정 있음 | 확인을 포함한 requestRecovery | S08 → 복구 검사 후 같은 커서, requestRecoveryRemeasurement |
| 첫 측정 전 자동 보류·실패한 시도 없음 | 확인을 포함한 resume | S08에서도 재개 가능, 같은 커서에서 requestExecutionSample |
| SERVICE_RESTARTED / SERVICE_STOPPED / CLIENT_DISCONNECTED | 확인을 포함한 resume | 같은 커서에서 새 측정. 실행 전이면 장치 점검부터 |
| 새/알 수 없는 사유 | 실패한 현재 측정이 있으면 requestRecovery, 없으면 resume | 서버가 반환한 경로 사용 |
| 백그라운드 오류가 아직 지속 | 기존 503 SERVICE_UNAVAILABLE | 서비스 점검·재시작 후 새 보류 기록으로 재확인 |

cancel은 모든 미종료 보류에서 허용됩니다. 실제 장치 정지 실패 시 취소 확정은 거절될 수 있습니다. 준비 중 재시작한 세션은 resume 성공 후 preparing으로 돌아가므로 필수 사람 확인을 건너뛸 수 없습니다. execution 생성 전 점검 중/점검 완료 보류는 awaitingDeviceCheck로 복귀하여 새 장치 점검이 필요합니다.

requestRecovery는 기존처럼 현재 cursorId와 실패한 blockedAttemptId가 필요합니다. 없는 시도·다른 회차를 임의로 만들어 보내지 않습니다. 유효한 실패 시도 없이 요청하면 기존 INVALID_STATE/CURSOR_CONFLICT입니다. 사용자 일시정지에 실패한 측정이 존재해도 2.0 권장 경로는 resume입니다.

## 작업자 확인: 요청과 서버 기록

2.0의 resume 및 requestRecovery에는 `confirmation`이 필수입니다. 별도 확인 ID를 발급받는 단계는 없습니다. 세션 소유 연구생만 명령을 보낼 수 있으며 actorId는 서버 인증으로 결정합니다.

```json
{
  "requestId":"resume-01",
  "expectedRevision":13,
  "command":{
    "type":"resume",
    "confirmation":{
      "holdId":"hold-example",
      "cursorId":"cursor-example",
      "conditionsConfirmed":true,
      "installationConfirmed":true,
      "confirmedAt":"2026-11-24T05:00:00Z"
    }
  }
}
```

holdId·cursorId·revision은 GET /sessions/{id}의 실제 값으로 교체하세요. 실행 전에는 cursorId를 null로 보냅니다. confirmedAt은 작업자가 두 확인을 마쳤을 때의 시간대 포함 ISO 시각입니다. 앱과 보드의 시계 동기화가 필요합니다.

- 두 항목 모두 boolean true여야 합니다. 서버는 클릭 사실을 기록할 뿐 물리 설치를 자동으로 검증했다고 주장하지 않습니다.
- 확인은 현재 holdId와 현재 cursorId에 묶입니다. 재보류·서버 재시작으로 holdId가 바뀌면 이전 확인은 무효입니다.
- 확인 시각은 30초 이내여야 하고 서버보다 5초 이상 미래이면 거절합니다. naive 시각은 스키마 422입니다.
- 검증에 통과한 확인은 human evidence `resumeConfirmed`에 저장합니다. actorId·서버 recordedAt·앱 confirmedAt·holdId·cursorId·두 확인 항목을 보존합니다.
- inline 센서 결과는 resumeChecks[]와 sensor evidence `resumeDeviceChecked`로 성공·실패 모두 저장합니다. holdId·cursorId·confirmationEvidenceId·checkId로 연결합니다.
- 센서 검사가 실패하면 held를 유지하고 해당 센서 오류 423과 session을 반환합니다. 같은 회차의 이전 유효 측정은 보존합니다.
- 장치 출력 적용 실패도 재개로 확정하지 않습니다. 확인·센서 검사 근거는 보존하고 새 ACTUATOR_FAILURE 보류를 기록합니다.
- 확인 누락·불일치·만료는 센서를 읽기 전에 거절합니다. 기존 정지 출력 유지 로직은 별개입니다.

requestRecovery의 예시입니다.

```json
{
  "requestId":"recovery-01","expectedRevision":16,
  "command":{
    "type":"requestRecovery","cursorId":"cursor-example","blockedAttemptId":"sample-failed",
    "confirmation":{
      "holdId":"hold-example","cursorId":"cursor-example",
      "conditionsConfirmed":true,"installationConfirmed":true,
      "confirmedAt":"2026-11-24T05:00:00Z"
    }
  }
}
```

복구는 기존 비동기 검사 흐름입니다. 응답의 pendingJob을 기다리고 execution.recoveries의 최종 상태를 확인합니다. recovery.confirmationEvidenceId에 작업자 확인을 연결합니다. 성공해도 recoveryCheck 측정은 유효 회차가 아니며 **requestRecoveryRemeasurement → 새 측정 → completeExecutionStep**이 필요합니다. 검사는 실패할 수도 있고 다시 실패하면 새 holdId에 대해 재확인해야 합니다.

resume 성공도 보류 전의 ready 측정을 승인하지 않습니다. 같은 커서에서 requestExecutionSample로 새 값을 받아 완료해야 합니다. 모든 커서 이동은 기존 completeExecutionStep의 승인 조건을 그대로 사용합니다.

## 오류와 응답 유실

| HTTP / 코드 | 의미·앱 처리 |
| --- | --- |
| 422 RESUME_CONFIRMATION_REQUIRED | 누락 또는 두 항목 중 false. 다시 확인 |
| 409 RESUME_CONFIRMATION_MISMATCH | 다른 holdId/회차. 최신 세션 조회 |
| 423 RESUME_CONFIRMATION_EXPIRED | 30초 초과 또는 5초 초과 미래. 시계 확인 후 새 확인 |
| 409 HOLD_ACTION_NOT_ALLOWED | 보류 경로가 다름. details.allowedCommands 확인 |
| 423 SENSOR_DISCONNECTED 등 기존 센서 코드 | held 유지, 실패 검사 근거와 session 표시 |
| 409 REVISION_CONFLICT | 최신 revision 조회 후 새로운 사용자 요청 |
| 409 REQUEST_CONFLICT | 같은 ID에 다른 본문 사용 금지 |
| 401 / 403 | 인증/역할/소유권 문제 |

처리 결과를 받지 못했다면 **requestId·Idempotency-Key·expectedRevision·confirmation.confirmedAt을 포함한 원래 본문 전체를 그대로 재전송**합니다. 서버가 이미 처리했다면 확인이 30초를 넘었어도 최초 응답을 재현하며 장치 검사를 다시 하지 않습니다. 다른 상태를 확인하고 새 동작을 보내려면 새 requestId·최신 revision·현재 holdId·새 confirmedAt을 사용하세요. 실패 응답도 같은 ID에 저장됩니다.

기존 1.0의 resume와 requestRecovery에 confirmation이 없었던 요청의 멱등 fingerprint를 유지합니다. session 생성에 추가 필드를 생략했던 과거 요청도 그대로 재현합니다.

## 검증 및 반영 순서

tests/test_resume_contract.py는 같은 커서·기존 유효 측정 보존, 확인 누락·false·만료·불일치, inline 실패와 재시도, 시도 없는 자동 보류, 실패 시도 복구와 재측정, 알 수 없는 보류의 기본 경로, 응답 유실, 재보류·재시작 무효화, 준비 확인 우회 방지, 구버전 멱등성, 출력 실패 근거 보존을 격리 DB·모의 장치로 검증합니다. 실제 보드와 프론트 모바일 Playwright는 후속 통합 검증 대상입니다.

PR #17(정리·제출)을 먼저 통합 브랜치에 병합한 뒤 이 변경을 반영하세요. 프론트는 2.0 확인 요청과 경로 파서를 함께 준비해야 합니다. 운영 서버는 기존 handson-backend.service를 사용하며 uvicorn을 직접 실행하지 않습니다. 코드 반영 후 진행 중인 실험이 없을 때 기존 사용자 서비스를 재시작합니다.

AI가 제안한 resume도 실제 명령 실행은 별개입니다. 프론트는 AI 결과에 사람의 확인을 임의로 채우지 말고 현재 보류에 대해 작업자 입력을 받은 뒤 confirmation을 붙여 전송해야 합니다.
