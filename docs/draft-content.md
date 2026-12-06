# 준비물·주의사항: 초안 생성 → 수정 → 승인

## 수정한 문제

기존 초안 생성은 confirmedText를 한 단계에 넣고 materials/precautions를 빈 배열로 고정했습니다. PATCH도 두 항목을 받지 않았으며 승인 시에는 검토한 준비물 대신 기본 키트 equipment를 사용했습니다. 이제 생성·수정·승인·조회에서 두 목록을 보존합니다.

## 생성

POST /api/v1/procedures/drafts에서 선택적으로 materials와 precautions 문자열 배열을 받습니다. 전달한 배열은 원문 추출보다 우선하며 명시적인 []도 유지합니다. 각 목록은 최대 50개, 항목은 공백 제거 후 1~500자이며 null은 거절합니다.

```json
{
  "requestId":"draft-materials-01",
  "title":"환경 대응형 센서 노드 검증",
  "confirmedText":"준비물은 Orange Pi 5 Plus, 초음파 거리 센서, 조도 센서, LED, 브레드보드, 점퍼선, 전원 장치입니다.",
  "precautions":["검토한 주의사항"]
}
```

materials를 생략하면 위 원문에서 7개가 추출됩니다. `준비물은`, `준비물:`, `필요한 장비는`, `필요한 부품은`처럼 명시한 목록만 대상으로 쉼표·가운뎃점·및으로 나눕니다. precautions를 생략하면 `주의사항은` 또는 `주의사항:`으로 명시한 문구만 추출합니다. 일반 작업 설명의 조건문을 임의로 주의사항으로 분류하지 않습니다.

구분자가 없는 STT 목록은 목록 전체를 알려진 부품명과 연결어로 해석할 수 있을 때 분리합니다. 알 수 없는 표현이 섞이면 `준비물은 ...입니다 먼저 ...`에서 다음 지시문을 제외한 목록 문구를 그대로 보존하고 `contentExtraction.ambiguousMaterials=true`로 표시합니다. 숙련자는 원문을 편집하거나 준비물 배열을 직접 입력해 확인할 수 있습니다.

출처는 generator=transcript-rules-v1, dataOrigin=simulation, contentExtraction.method=explicit-transcript-rules-v1입니다. contentExtraction.sources에는 provided/explicit-transcript/not-found를 표시하며 requiresReview=true입니다. 이는 규칙 기반 추출이고 온디바이스 LLM 호출·완전한 AI 절차 생성으로 표시하지 않습니다. 단계 needsReview 및 pendingItems를 유지하므로 검토 전에 자동 승인하지 않습니다.

## 수정: 필요한 항목만 저장

기존 PATCH /api/v1/procedures/{id}/draft가 부분 수정을 지원합니다. requestId와 expectedRevision 외에 title/steps/pendingItems/execution/materials/precautions 중 최소 하나를 보냅니다. 생략한 항목은 기존 값을 보존합니다. materials/precautions의 []는 명시적인 비우기이고 null은 거절합니다. steps는 최소 한 단계이며 execution:null로 정책을 삭제할 수 없습니다.

```json
{
  "requestId":"draft-materials-edit-01",
  "expectedRevision":4,
  "materials":["Orange Pi 5 Plus","초음파 거리 센서","조도 센서","LED","브레드보드","점퍼선","전원 장치"]
}
```

위 revision은 예시입니다. 실제 GET 응답의 최신 revision을 사용하세요. 단계와 실행 기준을 아직 검토하지 않은 초안에서도 준비물만 수정할 수 있고, 승인 조건은 계속 검사합니다. 기존 전체 필드 PATCH도 그대로 받습니다. 과거 선택 필드 미포함 요청의 멱등 fingerprint를 보존합니다. 동일 요청 재전송은 최초 응답을 반환하고 내용 변경·오래된 revision은 기존 409입니다.

제목만 바꿀 때는 같은 PATCH 요청에 `requestId`, `expectedRevision`, `title`을 보냅니다. 제목은 1~120자 문자열입니다.

## 승인·조회

승인 시 초안 materials를 승인 절차의 materials와 equipment에 같은 내용으로 복사하고 precautions도 복사합니다. 검토한 목록을 기본 키트 목록으로 대체하지 않습니다. 명시적으로 빈 배열인 경우 빈 배열 그대로 유지합니다. 이미 승인된 버전은 변경하지 않고 새 승인 버전에만 수정 내용을 반영합니다.

프론트는 초안 화면에서 draft.materials/draft.precautions를 사용하고 수정 요청에도 해당 배열을 포함해야 합니다. 승인 전 미리보기에서 현재 초안 값을, 승인 후 상세에서 response.materials 또는 response.equipment를 사용하면 됩니다. 기존 필드 외 별도 AI 출력이 있다면 동일 배열로 매핑해 생성 또는 수정 API에 전달할 수 있습니다.

## TEST4 같은 기존 기록

배포만으로 기존 초안·승인본·세션을 자동 수정하지 않습니다. 기존 초안을 GET으로 조회한 뒤 최신 revision으로 materials를 PATCH하면 단계·정책·원문을 보존하면서 수정할 수 있습니다. 이미 승인된 버전은 그대로 두고 수정한 초안을 새 버전으로 승인합니다.

확인한 TEST4 STT에는 `오렌지파이 5러스`, `에리디`, `전파선`처럼 인식이 불명확한 표현과 구분자 누락이 있습니다. 원문을 숙련자가 확인하고, 의도한 준비물 7개를 직접 입력하거나 구분자를 보완해 새 초안을 생성해야 합니다. 이 수정은 잘못 인식한 단어를 자동으로 정답으로 바꾸지 않습니다.

운영 반영은 기존 handson-backend.service 사용자 서비스를 사용합니다. PR 병합·코드 갱신 후 진행 중인 실험이 없을 때 서비스만 재시작합니다. 운영 .env·DB·기존 TEST4를 이 변경 작업에서 직접 수정하지 않았습니다.
