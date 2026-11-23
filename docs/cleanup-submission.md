# API-10 · 실험 정리와 결과 제출 계약

프론트 `api-10-edge-submission-contract.md` 및 HandsOn-Frontend #42·#43에 대응합니다. OpenAPI 버전 0.2.0, 기존 세션 schemaVersion 1.0, 절차 버전 1.1.0은 서로 다른 버전입니다.

## 적용과 호환성

**새 프론트는 세션 생성에 `workflowVersion:"2.0"`을 반드시 전송합니다.** 생략하거나 1.0이면 기존처럼 마지막 회차에서 completed가 됩니다. 기존 DB·completed 결과 ID·공개 조건을 유지하고 과거 세션을 변환하지 않습니다. 앱의 새 상태 파서와 복귀 경로를 함께 적용해야 합니다.

```http
POST /api/v1/sessions
Authorization: Bearer demo-operator-token
Idempotency-Key: create-cleanup-01
Content-Type: application/json

{"requestId":"create-cleanup-01","workflowVersion":"2.0","procedureId":"kit-distance","procedureVersion":"1.1.0"}
```

## 상태와 복귀

| phase | 화면과 다음 동작 | 숙련자 결과 공개 |
| --- | --- | --- |
| running | 기존 측정 흐름 | 아니오 |
| awaitingCleanup | S12 측정 요약 또는 S13 정리 | 아니오 |
| readyToSubmit | S14 제출 전 요약 | 아니오 |
| completed + submission.status=submitted | S15 제출 완료 | 예 |
| cancelled | 취소 안내 | 아니오 |

마지막 completeExecutionStep은 측정·근거를 저장하고 `execution.cursor=null`, `measurementCompletedAt`을 기록한 뒤 awaitingCleanup으로 전환합니다. 종료된 각 커서는 execution.attempts[].cursor와 measurementAccepted 이벤트에 보존됩니다. 같은 명령에서 받은 LED off 응답을 정리 근거로 재사용합니다.

출력 종료에 실패하면 HTTP 423 CLEANUP_OUTPUT_FAILED이지만 **마지막 측정은 저장되고 phase는 awaitingCleanup**입니다. 오류 본문의 session으로 S13을 표시하고 requestCleanup으로 출력 종료만 재시도합니다. 마지막 측정 명령을 새 ID로 반복하지 않습니다.

GET /sessions/{id}로 측정·근거·정리 진행을 복원합니다. 연구생 홈 ongoingSession.phase로 분기하세요. 기존 호환 필드 status는 running/held로 유지되므로 새 흐름에서 status만으로 분기하지 않습니다. pendingSessions에는 장치 해제 후 아직 제출하지 않은 세션도 모두 포함하며 ongoingSession은 장치를 사용 중인 세션을 우선합니다.

## 정리 명령과 출력 근거

모든 명령은 기존 POST /api/v1/sessions/{id}/commands로 보냅니다. 예시 revision은 설명용이며 **직전 응답의 실제 revision**을 사용하세요.

```json
{"requestId":"cleanup-retry-01","expectedRevision":18,"command":{"type":"requestCleanup"}}
```

cleanup.attempts[]에는 attemptId, status(passed/failed), requestedAt, completedAt, validUntil, bootId, response, evidenceId 및 실패 issue를 보존합니다. requestCleanup은 동기 처리이며 별도 처리 중 상태는 없습니다.

출력 종료 근거는 **LED 어댑터의 off 명령 성공 응답**입니다. 물리 광학 검출이나 회로 전체의 전원 차단을 의미하지 않습니다. 이 근거가 실제 장치 기준에 충분한지는 장치 담당자가 확인해야 합니다. 전원·케이블·보관은 작업자 확인으로 별도 기록합니다.

```json
{"requestId":"cleanup-power-01","expectedRevision":19,"command":{"type":"setCleanupCheck","checkId":"powerOff","checked":true}}
```

필수 순서는 **powerOff → cables → storage**입니다. 각 항목의 confirmedAt과 사람 근거 evidenceId를 서버가 저장하고 마지막 항목에서 readyToSubmit으로 전환합니다. checked:false는 허용하지 않습니다. 실제 정리 완료 기록은 되돌리지 않으며 이미 확인한 항목에 true를 보내도 근거를 중복 생성하지 않습니다.

- 출력 응답은 powerOff 확인 전까지 30초 유효합니다. 만료되거나 서버가 재시작되면 requestCleanup으로 off 응답을 새로 받아야 합니다.
- powerOff 확인 시 deviceReleasedAt을 저장하고 장치 사용권을 해제합니다. 이후 새 세션을 만들 수 있습니다. 이전 세션의 사람 확인·제출·취소는 새 세션의 장치를 제어하지 않습니다.
- powerOff 이후에는 당시 출력 근거를 보존하며 센서·LED를 다시 호출하지 않습니다. 회로를 분리해도 나머지 확인과 제출이 가능합니다. **API가 실행 중인 오렌지파이와 앱의 네트워크 연결은 제출까지 유지**해야 합니다.
- 재시작 후 awaitingCleanup/readyToSubmit과 사람 확인을 유지합니다. powerOff가 미확인인 이전 부트의 출력 응답만 재확인해야 합니다. 측정 단계로 되돌리지 않습니다.

## 제출 전 요약·최종 제출

소유 연구생은 GET /api/v1/results/{sessionId}로 제출 전 preview를 조회합니다. 조건 ID·회차는 session.execution.attempts[].cursor, 원본 측정은 attempts[].report.diagnostics.sensors[].readings, 확정 상태는 status=valid, 근거는 session.evidence, 복구 이력은 execution.recoveries입니다. 조건별 집계 표시값은 이 원본에서 계산합니다. 별도 집계값은 추가하지 않습니다.

시간순 이벤트는 /sessions/{id}/history, 원본 내보내기는 /sessions/{id}/export?format=json|csv를 사용합니다.

```json
{"requestId":"submit-01","expectedRevision":22,"command":{"type":"submitResult"}}
```

서버는 조건별 모든 회차의 유효 측정과 measurementAccepted 근거, 출력 종료 성공, 필수 작업자 확인 3개를 검사합니다. 제출 시 새 센서값을 요구하지 않습니다. 수락 응답은 Session이며 다음 주요 필드를 포함합니다(전체 응답에는 측정·근거·정리도 있습니다).

```json
{
  "sessionId":"session-example",
  "phase":"completed",
  "revision":23,
  "resultId":"session-example",
  "submittedAt":"2026-11-24T05:00:00Z",
  "submission":{
    "status":"submitted",
    "sessionId":"session-example",
    "resultId":"session-example",
    "submittedAt":"2026-11-24T05:00:00Z"
  }
}
```

**resultId=sessionId**입니다. 숙련자 홈 results[].id, 연구생 recentResults[].id, /results/{id}, /results/{id}/reviews가 같은 ID를 사용합니다. 별도 결과 문서를 중복 생성하지 않고 세션의 submission과 resultSubmitted 이벤트를 원자적으로 저장합니다.

2.0 세션은 제출 수락 전 숙련자 홈·세션 목록에 나타나지 않습니다. 숙련자의 세션 상세·history·결과 상세·export도 공개 전 404이며 검토 요청은 409입니다. 소유 연구생의 preview·export는 허용합니다. 제출 후 기존 API-08 조회·검토를 그대로 사용합니다. 예전 completed 결과는 기존대로 공개합니다.

## 응답 유실·동시 요청·오류

Idempotency-Key 헤더는 선택이며, 보낸다면 requestId와 같아야 합니다. 응답 유실 시 **requestId·expectedRevision·command를 바꾸지 말고 동일 헤더와 본문을 재전송**하면 최초 결과와 X-Idempotent-Replay=true를 받습니다. GET으로 재조회해 submission.resultId를 확인해도 됩니다.

서로 다른 ID로 같은 revision에서 동시 제출하면 하나는 200, 나머지는 409 REVISION_CONFLICT입니다. 최신 revision으로 재제출하면 409 ALREADY_SUBMITTED와 details.resultId를 받습니다. DB 즉시 트랜잭션으로 세션당 submission과 resultSubmitted 이벤트를 한 건만 저장합니다.

오류 응답도 같은 ID에 보존됩니다. 상태를 수정한 뒤 재시도할 때에는 최신 revision과 새 requestId를 사용합니다. 같은 ID에 내용을 바꾸면 409 REQUEST_CONFLICT입니다.

| 상황 | HTTP / error.code | 앱 처리 |
| --- | --- | --- |
| 측정 중 정리·제출 | 409 INVALID_STATE | phase 재조회 |
| 1.0 세션에 새 명령 | 409 WORKFLOW_VERSION_REQUIRED | 2.0 새 세션 생성 |
| 출력 종료 실패 | 423 CLEANUP_OUTPUT_FAILED | 오류 session 표시 후 requestCleanup |
| 출력 종료 근거 없음·실패 | 423 CLEANUP_OUTPUT_REQUIRED | requestCleanup |
| 출력 응답 만료·이전 부트 | 423 CLEANUP_OUTPUT_EXPIRED | requestCleanup |
| 항목 순서 오류·필수 누락 | 422 CLEANUP_CHECK_ORDER / CLEANUP_INCOMPLETE | 확인 항목 안내 |
| 확인 취소 | 409 CLEANUP_CHECK_IRREVERSIBLE | 서버 확인 기록 유지 |
| 장치 해제 후 출력 재제어 | 409 CLEANUP_DEVICE_RELEASED | 나머지 확인·제출만 진행 |
| 유효 측정·근거 누락 | 422 MEASUREMENTS_INCOMPLETE | 기록 점검, 성공 안내 금지 |
| 오래된 revision | 409 REVISION_CONFLICT | GET 후 새 ID로 요청 |
| 이미 제출됨 | 409 ALREADY_SUBMITTED | details.resultId 조회 |
| 토큰 누락 / 역할·소유권 불일치 | 401 / 403 | 인증·접근 권한 확인 |
| 공개 전 숙련자 조회 | 404 RESULT_NOT_SUBMITTED | 제출 전 비공개 |

백그라운드 장치 작업 오류는 기존 503 SERVICE_UNAVAILABLE입니다. 사람 정리 확인·제출은 장치를 호출하지 않으므로 이 오류가 있어도 기록할 수 있습니다. 다른 실행 모드의 세션은 기존 EXECUTION_MODE_MISMATCH 정책을 따릅니다.

## 검증과 보드 반영

tests/test_cleanup_submission.py는 마지막 회차 비공개, 실패·재시도, 순서·만료, 재시작 복원, 회로 분리 후 제출, 권한·revision, 동일 응답 재현, 다른 ID 동시 제출, 결과 ID 일치, 구버전 호환성을 검증합니다. 격리 DB와 모의 장치를 사용하며 실제 GPIO를 호출하지 않습니다. 실제 보드·모바일 Playwright 통합 검증은 프론트·보드 담당자의 후속 확인이 필요합니다.

운영 서버는 handson-backend.service로 자동 실행 중입니다. uvicorn을 직접 띄우지 않습니다. 진행 중인 실험이 없을 때 코드와 프론트의 2.0 파서를 함께 반영한 뒤 `systemctl --user restart handson-backend.service`로 적용합니다. .env·DB를 보존합니다. 이 변경은 보드 서비스를 직접 재시작하거나 운영 DB를 변경하지 않습니다.
