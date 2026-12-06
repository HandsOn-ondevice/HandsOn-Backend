# HandsOn Backend

HandsOn의 FastAPI 서버입니다. 오렌지파이에서 초음파 거리·조도 센서와 LED를 제어하고, 숙련자가 승인한 실험 절차를 연구생 앱에서 실행합니다. SQLite에 승인 버전, 세션, 사람의 확인, 센서 근거, 결과를 저장합니다. 서버는 **오렌지파이 한 대, 키트 회로 한 개, Uvicorn worker 한 개**를 기준으로 동작합니다.

## 로컬에서 실행

Python 3.11 이상이 필요합니다. 저장소 루트에서 실행합니다.

```sh
uv sync --frozen
uv run --frozen uvicorn app.main:app --host 127.0.0.1 --port 8080 --workers 1
```

uv 없이 서버만 실행할 때는 `python3 -m venv .venv`로 가상환경을 만들고 `.venv/bin/python -m pip install -r requirements.txt`로 실행 의존성을 설치합니다. 이후 `.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8080 --workers 1`로 시작합니다.

- [Swagger UI](http://127.0.0.1:8080/docs)에서 요청 스키마를 확인합니다. 앱 API 기본 경로는 `/api/v1`입니다.
- [상태 조회](http://127.0.0.1:8080/api/v1/system/health)는 인증 없이 호출합니다. `components`는 초기화된 어댑터를 보여 주며, AI 서비스의 응답 여부는 각 API로 확인합니다.
- 첫 실행 시 `data/handson.db`가 생성됩니다. 기본 환경은 `kit-lab`, 프로필은 `kit-distance-v1`, 기본 절차는 `kit-distance@1.1.0`입니다. 기본 절차 1.0.0도 조회할 수 있습니다.

| 역할 | 개발용 Bearer 토큰 | 서버 식별자 |
| --- | --- | --- |
| 연구생 · 작업자 | `demo-operator-token` | `operator-01` |
| 숙련자 · 모의 센서 제어 | `demo-expert-token` | `expert-01` |

상태 조회를 제외한 앱 API에는 역할에 맞는 토큰을 사용합니다. WebSocket은 세션 구독 시 별도로 인증합니다. LAN에서 접속하려면 [.env.example](.env.example)을 참고해 역할별 토큰과 웹 앱의 `HANDSON_CORS_ORIGINS`를 설정한 뒤 `uv run --frozen --env-file .env uvicorn app.main:app --host 0.0.0.0 --port 8080 --workers 1`로 실행합니다. 앱은 서버의 LAN IP와 8080 포트로 접속합니다. 로컬 실행에서 `.env`는 명시적으로 전달합니다.

## 숙련자와 연구생의 작업 흐름

| 담당 | 흐름 | 주요 API |
| --- | --- | --- |
| 숙련자 | 녹음 업로드 → 전사 → 원문 확인 → 초안 생성 → 제목·준비물·주의사항·단계·실행 기준 검토 → 승인 버전 발행 | `POST /recordings`, `POST /transcriptions`, `POST /procedures/drafts`, `PATCH /procedures/{id}/draft`, `POST /procedures/{id}/approve` |
| 연구생 | 승인 버전 선택 → 준비 확인 → 장치 점검 → 실행 시작 → 측정·단계 확인 → 정리·제출 | `GET /procedures`, `POST /sessions`, `POST /sessions/{id}/commands` |
| 숙련자 | 제출 결과 조회·검토. 필요한 경우 세션 이력을 JSON 또는 CSV로 내보냅니다. | `GET /home/expert`, `GET /results/{sessionId}`, `POST /results/{sessionId}/reviews`, `GET /sessions/{id}/export` |

승인된 절차 버전은 고정됩니다. 세션 생성 시 `procedureId`와 `procedureVersion`을 지정하면 서버가 해당 승인본으로 실행 스냅샷을 만듭니다. 새 세션에서 최신 승인본을 선택할 수 있고, 진행 중인 세션은 생성 당시의 버전으로 이어갑니다. 실행 시작 직전 거리·조도를 다시 확인합니다. 기준을 벗어나면 최근 점검값과 기준을 표시하고 장치 점검 단계로 돌아갑니다. 센서 근거와 작업자의 완료 확인은 각각 기록됩니다. [앱 연동 계약](docs/api-contract.md), [초안 검토와 승인](docs/draft-content.md), [절차 버전 검증](docs/validation/home-procedure-versions.md)

| 새 세션 옵션 | 동작 |
| --- | --- |
| `followProcedureSteps: true` | 숙련자가 승인한 사용자 절차에서 `confirmProcedureStep`을 순서대로 요청합니다. 측정이 필요한 단계에는 현재 회차의 유효 측정이 필요합니다. 모든 단계 확인 후 `completeExecutionStep`으로 회차를 확정합니다. 기본 키트 절차와 옵션을 생략한 세션은 기존 회차 흐름을 사용합니다. |
| `workflowVersion: "2.0"` | 마지막 회차 확정 → `awaitingCleanup` → 정리 확인 → `readyToSubmit` → `submitResult` → `completed`. 제출 후 숙련자에게 공개됩니다. 생략 시 1.0 흐름으로 마지막 회차에서 완료됩니다. |
| `resumePolicyVersion: "2.0"` | 보류 유형에 따라 작업자 확인을 받은 재개 또는 복구 점검을 요청합니다. 복구 점검에 성공하면 현재 회차를 다시 측정합니다. |

명령에는 사용자 동작별 `requestId`와 최신 `expectedRevision`을 보냅니다. 응답을 받지 못해 동일 요청을 다시 보낼 때는 원래 본문과 ID를 사용합니다. 비동기 점검과 측정 결과는 HTTP polling 또는 WebSocket으로 받습니다. 작업자 heartbeat가 만료되거나 서버가 재시작되면 미완료 작업은 보류 경로로 복구합니다. [정리·제출](docs/cleanup-submission.md), [일시정지·재개](docs/pause-resume.md), [측정 유효시간](docs/measurement-freshness.md)

## 센서 모드와 시연

| 설정 | 센서·LED | 데이터 경로 |
| --- | --- | --- |
| `HANDSON_MODE=simulation` (기본값) | 모의 센서·LED | `$HANDSON_DATA_DIR/handson.db` |
| `HANDSON_MODE=hardware` | 보드의 거리·조도 센서, GPIO LED | `$HANDSON_DATA_DIR/handson.db` |
| `HANDSON_DEMO_SCENARIO=sensor-node-v1` | 대본용 모의 센서·STT·명령·초안. hardware 모드에서는 LED를 실제 GPIO로 제어합니다. | `$HANDSON_DATA_DIR/scripted-demo/handson.db` |

`HANDSON_DATA_DIR`의 기본값은 `data`입니다. 데이터 출처 표시에는 응답의 `dataOrigin`을 사용합니다. 대본 시연의 센서 출처는 `simulation`이며 개별 LED 적용 결과는 자체 출처를 가집니다. 일반 hardware 모드에서 센서 읽기가 실패하면 오류와 함께 값이 비어 있는 응답을 반환합니다. 조도 단위는 ADC입니다.

모의 모드로 서버를 켠 뒤 다른 터미널에서 `uv run --frozen python scripts/demo.py`를 실행합니다. 준비와 점검을 마친 후 모의 timeout으로 보류를 만들고, 복구·재측정 후 기본 절차에 따른 유효 측정 3회를 확인합니다. 미종료 세션이 있으면 `DEVICE_BUSY`를 반환합니다.

숙련자 토큰으로 `POST /api/v1/simulation`에 `{"requestId":"scenario-001","config":{"scenario":"timeout"}}`을 보내 개별 시나리오도 재현할 수 있습니다. 지원 시나리오는 `normal`, `disconnected`, `timeout`, `stale`, `frozen`, `outOfRange`, `error`, `invalidUnit`, `nullValue`, `futureTimestamp`입니다. `distanceCm`과 `ledFailure`로 거리값과 LED 실패를 제어합니다. [대본 시연과 정상 모드 복귀](docs/scripted-demo.md), [실제 하드웨어 검증 기록](docs/validation.md)

## 음성·AI 연동

보드 서비스 URL과 대응하는 토큰 파일을 [환경 변수 예시](.env.example)에 따라 설정합니다. 센서 모드와 음성 어댑터는 각각 설정할 수 있습니다.

| 연결 | 서버 동작 |
| --- | --- |
| `HANDSON_STT_URL` | 저장 녹음 또는 실행 중 음성을 보드에서 전사합니다. 미설정 시 등록한 모의 전사를 사용할 수 있고, 일반 모드에서 전사 경로가 없으면 `503 STT_NOT_CONNECTED`를 반환합니다. |
| `HANDSON_AGENT_URL` | 현재 세션 문맥에서 음성 명령 후보를 해석하고, 전용 생성기가 없을 때 확인 원문을 초안으로 구조화할 수 있습니다. 명령 제안은 `executed: false`로 반환되며 작업자가 확인한 뒤 별도 명령 요청을 보냅니다. |
| `HANDSON_DRAFT_URL` | `generationMode: auto` 또는 `ai` 요청을 전용 생성기에 전달합니다. 설정된 생성기가 실패하면 `DRAFT_UNAVAILABLE`, `ai` 모드에서 미설정이면 `DRAFT_NOT_CONNECTED`를 반환합니다. `rules` 모드는 검토용 규칙 초안을 생성합니다. |
| `HANDSON_TTS_URL` | `POST /speech`에서 재생할 WAV를 반환합니다. 미설정 시 `503 TTS_NOT_CONNECTED`를 반환합니다. |

초안의 `generation`과 `stepExtraction`으로 생성 방식과 단계 구조화 출처를 확인합니다. 승인에는 숙련자의 검토와 실행 기준 확정이 필요합니다. [AI 경로·오류·서비스 계약](docs/ai-integration-audit.md)

## 보드 운영과 개발 검증

보드에서는 기존 `handson-backend.service` 사용자 서비스가 실행을 관리합니다. 코드·설정 반영 후 진행 중인 작업을 확인하고 `systemctl --user restart handson-backend.service`로 재시작합니다. 하드웨어 모드에는 보드 측 측정 프로그램과 장치 권한이 필요합니다. 가상환경은 대상 기기에서 생성합니다. [설치·환경 설정·업데이트](docs/deployment.md), [팀 인계](docs/hardware-handoff.md)

```sh
uv run --frozen pytest -q
uv run --frozen ruff check app tests scripts
uv run --frozen ruff format --check app tests scripts
uv run --frozen python scripts/export_contract.py
```

CI는 Python 3.11·3.13에서 테스트, 린트, 포맷, OpenAPI 재생성 결과를 검사합니다. API를 변경하면 [OpenAPI](contracts/openapi.json)와 영향을 받는 [TypeScript 예제 클라이언트](contracts/handson-client.ts)를 확인합니다.

SQLite는 WAL을 사용하며 녹음 원본을 BLOB으로 저장합니다. 녹음은 파일당 25MiB까지 업로드할 수 있으며 자동 만료는 없습니다. 백업은 `uv run --frozen python scripts/backup.py /tmp/handson-backup.db`를 사용합니다. 운영 데이터의 경로 지정과 복원 순서는 [배포 문서](docs/deployment.md)를 따릅니다.

| 코드 | 담당 |
| --- | --- |
| `app/main.py`, `app/models.py` | HTTP·WebSocket·인증, 입출력 계약 |
| `app/engine.py`, `app/resumption.py`, `app/cleanup.py` | 실행 상태 전이, 재개, 정리·제출 규칙 |
| `app/service.py`, `app/storage.py` | 비동기 작업, 중복 요청 처리, SQLite 저장 |
| `app/catalog.py`, `app/draft_content.py`, `app/draft_generator.py` | 승인 절차, 전사문 기반 초안, 전용 AI 초안 생성 |
| `app/adapters.py`, `app/scripted_demo.py` | 센서·LED·음성 어댑터, 대본 시연 |
