# AI ↔ 백엔드 연동 점검 · 2026-11-24

## 경로별 결과

| 경로 | 서버 처리 | 이번 확인/보완 |
| --- | --- | --- |
| 숙련자 녹음 업로드 → 원본 저장 | POST /recordings | M4A의 audio/mp4·audio/m4a 외 audio/x-m4a도 동일 파일 검증 후 허용 |
| 저장 녹음 → STT | POST /transcriptions → 8768 /v1/stt/transcribe | 실제 STT 경로 유지, NaN·무한대·음수 duration 응답을 503으로 거절 |
| 원문 → 규칙 초안 | POST /procedures/drafts | PR #24의 준비물·주의사항 생성/수정/승인 보존, generation.modelCalled=false 명시 |
| 원문 → AI 초안 | 같은 POST → 별도 생성기 /v1/procedures/draft | 전용 게이트웨이·응답 검증·멱등성·동시 중복 방지 추가. PR #28의 /v1/agent/draft 어댑터도 보존하며 별도 생성기는 선택 사항 |
| 텍스트/짧은 녹음 → 명령 제안 | voice/interpret 및 voice/audio → 8767 | startExecution 누락, 현재 커서에 묶인 명확화 요청, 일반/복구 후 재측정 명령 연결 보완 |
| 사람 확인 → 실제 명령 | POST /sessions/{id}/commands | 기존 역할·소유권·revision·센서 검증 유지. AI 응답만으로 실행하지 않음 |
| 안내 문장 → 음성 파일 | POST /speech → 8768 /v1/tts/synthesize | WAV 응답 OpenAPI를 JSON이 아닌 binary audio/wav로 표시 |
| AI 서비스 HTTP 통신 | 토큰 인증 loopback | URL을 실제 호스트·포트로 검증하고 리다이렉트·환경 HTTP 프록시를 통한 토큰 전달 방지 |

## 명령 변환

에이전트의 proposal/startExecution을 서버의 readyToExecute 상태에서 같은 이름의 확인용 command로 연결합니다. clarification/requestVoiceClarification은 에이전트가 현재 커서에 대해 요청한 경우에만 서버 커서와 원문 발화로 다시 구성합니다. no_op·blocked·잘못된 kind/명령 조합은 실행 후보가 되지 않습니다.

일반 다시 측정 요청은 requestExecutionSample, 복구 성공 후 재측정이 필요한 상태라면 현재 커서의 마지막 recovered recoveryId를 사용한 requestRecoveryRemeasurement로 구성합니다. 에이전트가 준 커서·측정 ID를 그대로 실행하지 않습니다. 다른 세션·revision의 응답도 거절합니다.

모든 음성 결과는 executed=false이며 별도 commands 요청과 사람 확인이 필요합니다. resumePolicyVersion 2.0의 재개 제안에는 confirmationRequirements를 함께 반환합니다. 프론트는 실제 작업자 확인을 받고 confirmation을 추가해야 하며 AI가 확인을 대신 만들어서는 안 됩니다.

## 전용 AI 초안 생성 게이트웨이

PR #28 이후 기존 에이전트의 /v1/agent/draft 초안 구조화 경로가 추가됐습니다. auto 모드에서는 별도 생성기가 없을 때 이 경로를 보존합니다. stepExtraction.method/source로 출처를 확인하며, 이를 실제 LLM 추론으로 일괄 표시하지 않습니다. **아래 경로는 AI 팀과 맞추기 위한 새 계약이고 현재 실행 중인 서비스라고 주장하지 않습니다.**

실제 생성기가 준비되면 HANDSON_DRAFT_URL(루프백 HTTP 호스트와 실제 포트), HANDSON_DRAFT_TOKEN_FILE을 설정합니다. 기존 8767/8768 주소를 생성기로 가정해 넣지 않습니다.

POST /procedures/drafts의 generationMode:

- auto(기본): 전용 생성기가 설정되면 호출하고, 호출 실패 시 `503 DRAFT_UNAVAILABLE`을 반환합니다. 전용 생성기가 없으면 agent/draft를 사용하고, 해당 경로가 없거나 실패하면 검토용 규칙 초안을 반환합니다.
- rules: 항상 규칙 초안
- ai: 생성기 없으면 503 DRAFT_NOT_CONNECTED. 생성기 오류·잘못된 응답은 503 DRAFT_UNAVAILABLE이며 규칙 결과를 AI 결과처럼 대체하지 않음

성공한 AI 초안은 dataOrigin=onDeviceDraft, generation.mode=ai, generation.modelCalled=true, modelVersion을 기록합니다. modelCalled는 서비스 응답의 보고값을 검증한 것이며 모델 하드웨어 검증을 의미하지 않습니다. health의 components.draft는 초기화된 생성기가 있으면 onDeviceDraft, 없으면 rules:explicit-transcript-rules-v1입니다. health 자체는 외부 서비스에 호출하지 않습니다.

### 백엔드 → 생성기 요청

```http
POST /v1/procedures/draft
Authorization: Bearer <board-service-token>
Content-Type: application/json
```

```json
{"requestId":"draft-ai-01","title":"센서 노드 검증","confirmedText":"숙련자가 확인한 원문","environmentId":"kit-lab"}
```

### 생성기 → 백엔드 응답

```json
{
  "modelCalled":true,
  "modelVersion":"실제-생성-모델-버전",
  "steps":[{"id":"check-materials","title":"부품 확인","description":"준비물을 확인합니다.","needsReview":true}],
  "materials":["Orange Pi 5 Plus","초음파 센서"],
  "precautions":["숙련자가 검토할 주의사항"],
  "pendingItems":["명시되지 않은 기준 확인"],
  "execution":null
}
```

steps는 1~50개이고 ID는 중복될 수 없습니다. 목록은 기존 초안 항목 제한을 따릅니다. execution을 제안한다면 기존 ExecutionPolicy 스키마를 만족해야 하며 사람 검토가 계속 필요합니다. 승인·실행 상태 같은 허용하지 않은 필드는 응답에서 거절합니다.

서버는 모델이 needsReview=false나 빈 pendingItems를 보내도 모든 단계 검토와 원문·준비물·기준 검토를 요구합니다. 사람이 생성 요청에 명시적으로 전달한 materials/precautions는 모델 결과보다 우선합니다. 승인 시 생성 출처도 함께 보존합니다.

추론은 DB 쓰기 트랜잭션 밖에서 수행합니다. 같은 actor/requestId의 동시 요청은 한 번만 추론하고 성공 응답을 재현합니다. 서비스 오류는 저장하지 않아 동일 요청으로 재시도할 수 있습니다. 이미 성공한 요청은 생성기 설정이 없어져도 최초 결과를 재현합니다. 다른 본문에 같은 ID를 쓰면 기존 REQUEST_CONFLICT입니다. timeout은 100초, 동시 요청 대기 초과는 409 DRAFT_IN_PROGRESS입니다. 프론트가 더 짧게 기다리다가 응답을 잃었다면 동일한 본문·ID로 재시도하거나 GET 목록으로 결과를 확인해야 합니다.

## 아직 AI·프론트 측 작업이 필요한 부분

1. 실제 절차 생성 서비스 구현과 위 계약 연결. 백엔드 게이트웨이 테스트를 실제 모델 추론 완료로 간주하지 않습니다.
2. 현재 HandsOn-AI bridge의 _PHASES는 preparing/awaitingDeviceCheck/readyToExecute/running입니다. held 및 새 정리 상태는 지원하지 않아 에이전트 요청이 거절되고 백엔드의 명시적 simulation fallback으로 돌아갈 수 있습니다. AI 측에서 held 스냅샷과 새 상태의 미실행 정책을 맞춰야 자연어 재개를 온디바이스 모델 경로로 검증할 수 있습니다. 서버 상태를 running으로 위장해 보내지 않습니다.
3. 프론트는 음성 명확화·재측정 후보, 재개 확인 필드, TTS WAV Blob 재생·자막 대체, AI/규칙 초안 출처 표시를 실제 화면에서 통합 검증해야 합니다.
4. 운영 보드에서 실제 모델과 모바일 마이크·스피커를 함께 쓰는 리허설. 이 문서의 스텁 테스트와 별도입니다.

## 검증 범위

격리 DB·로컬 HTTP 스텁으로 기존 STT/TTS, 보완된 명령 제안, 전용 초안 생성기 계약·오류·멱등성·리다이렉트 차단을 검사합니다. 운영 세션을 실행·취소하거나 GPIO를 테스트하지 않습니다. PR #24는 이미 머지됐고 운영 OpenAPI에서 준비물 필드·부분 PATCH가 확인됐습니다. 실행 중인 측정을 확인해 추가 서비스 재시작은 수행하지 않았습니다.
