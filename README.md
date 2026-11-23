# HandsOn Backend

오렌지파이에 배포하는 로컬 API 서버입니다. **simulation과 실제 초음파·조도 센서·LED를 사용하는 hardware 모드**를 지원합니다. 2026-11-23 사용자 실행 결과로 실제 센서값 변화와 API 작업 시작 시 LED 점등·일시정지 시 소등을 확인했습니다. 마음AI·음성 입출력·Android 앱의 실제 API 연결은 별도 통합 대상입니다.

## 로컬 개발 환경에서 실행

운영 오렌지파이는 `handson-backend.service` 사용자 서비스로 자동 실행됩니다. 보드에서 uvicorn을 직접 실행하지 않습니다. 재시작은 `systemctl --user restart handson-backend.service`, 설정은 보드 저장소의 `.env`를 사용합니다. 아래 명령은 별도 로컬 개발 환경용입니다.

Python 3.11 이상이 필요합니다. 현재 개발 환경의 Python 3.13에서 검증했습니다.

```sh
cd HandsOn-Backend
uv sync --frozen
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8080 --workers 1
```

uv가 없으면 프로젝트 루트에서 다음을 실행합니다. 각 OS·CPU에서 가상환경을 따로 만들고, 맥북의 `.venv`를 보드로 복사하지 않습니다.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8080 --workers 1
```

- API 문서: [Swagger UI](http://127.0.0.1:8080/docs)
- 상태 확인: [health](http://127.0.0.1:8080/api/v1/system/health)
- API 명세: `/openapi.json`, 저장된 명세는 `contracts/openapi.json`
- 기본 데이터: 첫 실행 시 `data/handson.db` 생성. 기본 거리 절차 `kit-distance@1.1.0`(유효시간 30초) 등록. 기존 1.0.0은 보존

앱·다른 노트북에서 접속할 때는 `--host 0.0.0.0`으로 실행하고 같은 공유기에서 **서버 기기의 LAN IP:8080**을 사용합니다. 오렌지파이 최종 주소도 같은 방식입니다. 맥북 USB 연결은 필요하지 않습니다. 최초 OS 설치·SSH 준비는 별도 작업입니다.

## 인증과 모의 데이터 표시

| 역할 | 개발용 기본 Bearer 토큰 | 서버 식별자 |
|---|---|---|
| 작업자 | `demo-operator-token` | `operator-01` |
| 숙련자·시뮬레이션 제어 | `demo-expert-token` | `expert-01` |

상태 조회 외 API에는 `Authorization: Bearer ...`가 필요합니다. 토큰은 로그인 UI 역할 선택과 별개인 서버 권한입니다. 현재는 2인 역할의 로컬 개발 인증이며 회원가입·실사용자 계정 시스템은 포함하지 않습니다. LAN에 공유할 때는 `.env.example`을 참고해 두 토큰을 각각 바꾸고, 해당 환경변수를 서버에 전달하세요. `.env`는 자동으로 읽지 않습니다. 예: `uv run --env-file .env uvicorn app.main:app --host 0.0.0.0 --port 8080 --workers 1`.

`HANDSON_MODE=simulation`(기본값) 또는 `hardware`로 실행합니다. 상태 조회·새 세션·이벤트·근거·측정 보고서에 해당 출처를 표시하고, 과거 기록은 원래 출처를 유지합니다. `source: api`만으로 실측 여부를 판단하지 않습니다. 실제 센서 실패는 오류와 값 없음으로 반환하며 모의값으로 대체하지 않습니다. STT·명령 해석·초안은 하드웨어 모드에서도 명시적인 모의 구현입니다. 자세한 표시 기준은 `docs/api-contract.md`를 참고하세요.

## 개발된 기능

- 환경·장치·작업 프로필·승인 절차 목록/버전 상세
- 준비 체크 5개와 서버 장치 점검, 비동기 점검 접수/결과
- 세션 생성·조회·동일 회로의 중복 실행 차단
- 조건·회차 커서, 비동기 측정, 서버 안정화 대기, 최신성·단위·숫자·범위 검사
- 사람의 명시적 완료 확인과 센서 근거를 분리해 저장
- 일시정지·재개·취소, 센서 오류 보류·재확인·새 회차 측정
- 명령 중복 방지, revision 충돌, 잘못된 회차·측정·늦은 작업 결과 차단
- SQLite 트랜잭션으로 세션·이벤트·명령 결과 저장, 재시작 시 보류 복구
- WebSocket 이벤트 재전송·상태 갱신, HTTP polling, heartbeat 만료 보류
- 연구생/숙련자 홈 요약, 결과 조회·숙련자 검토, JSON/CSV 내보내기
- 녹음 업로드·원본 보관/조회, 명시적 모의 STT 텍스트 등록·변환 결과 조회
- 확인 텍스트에서 모의 초안 생성 → 사람 검토 → 기준 입력 → 불변 승인 버전 발행
- 고정 문장 기반 모의 의도 해석. 해석 결과는 후보이며 실행하지 않음
- 실행 데모 스크립트, 온라인 SQLite 백업, systemd 배포 템플릿

**실제 STT/TTS는 미연결**입니다. 오디오만 업로드하면 임의 텍스트를 생성하지 않습니다. 모의 전사 텍스트를 등록하지 않으면 STT는 `503 STT_NOT_CONNECTED`, 음성 합성은 `503 TTS_NOT_CONNECTED`를 반환합니다. 실제 LLM 성능을 검증한 결과는 아닙니다.

## 실제 하드웨어 연결

`docs/deployment.md`에 외부 측정 파일, 권한, DB 쓰기 권한, 보드 업데이트 절차를 정리했습니다. 하드웨어 모드는 보드의 측정 프로그램이 필요하며 저장소를 복제하는 것만으로 준비되지 않습니다.

```sh
# 보드: 권한 설정 후 새 SSH 접속에서 실행
HANDSON_MODE=hardware .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8080 --workers 1
```

```sh
# 맥북: 서버는 보드에서 실행한 채 실제 LED를 사람이 관찰
python3 scripts/check_hardware_led.py --url http://192.168.1.2:8080
```

팀 전달용 정보는 `docs/hardware-handoff.md`, 실제 관찰 결과는 `docs/validation.md`에 있습니다.

## 모의 모드 전체 시연

서버를 실행한 뒤 프로젝트 루트의 다른 터미널에서:

```sh
.venv/bin/python scripts/demo.py
```

이 스크립트는 실제 HTTP 요청으로 다음을 실행합니다.

1. 모의 정상 센서 설정 → 새 세션 → 사람 준비 확인 → 장치 점검
2. 첫 회차 측정 → timeout 주입 → 서버 보류 확인
3. 센서 정상화 → 복구 점검 → 같은 회차의 새 측정 → 명시적 완료
4. 나머지 2회 측정·완료 → 결과의 유효 측정 3회 확인

미종료 세션이 있으면 새 시연을 만들지 않고 `DEVICE_BUSY`를 반환합니다. `/sessions`로 해당 세션을 확인해 이어서 작업하거나, 현재 revision으로 `cancel` 명령을 직접 요청한 뒤 실행하세요. 데모가 기존 기록을 지우거나 활성 세션을 임의 취소하지 않습니다.

## 모의 센서 시나리오

```sh
curl -X POST http://127.0.0.1:8080/api/v1/simulation \
  -H 'Authorization: Bearer demo-expert-token' \
  -H 'Content-Type: application/json' \
  -d '{"requestId":"scenario-001","config":{"scenario":"timeout"}}'
```

| scenario | 모의 응답 |
|---|---|
| `normal` | 기본 20cm, 읽을 때마다 새 시각·sequence |
| `disconnected` | 미연결·값 없음 |
| `timeout` | 응답 제한 시간 초과·값 없음 |
| `stale` / `frozen` | 5분 전 시각의 오래된 응답 fixture |
| `outOfRange` | 999cm |
| `error` | 센서 읽기 오류 |
| `invalidUnit` | cm 대신 m |
| `nullValue` | 정상 표시지만 숫자 누락 |
| `futureTimestamp` | 미래 관측 시각 |

`distanceCm`으로 정상 시나리오의 값을, `ledFailure: true`로 모의 LED 적용 실패를 지정할 수 있습니다. 상태 변경은 실행·시작 대기 세션의 보류로 즉시 반영됩니다. 정상으로 되돌려도 자동 완료·자동 재개하지 않습니다.

초기 **15~25cm / 조도 1500 ADC 이상 / 0.2초 대기 / 최신성 30초 / 점검 유효시간 30초 / 조건 1개×3회**는 개발용 시연 정책입니다. 실제 센서 사양·성능·안전 기준으로 사용할 수 없습니다. 승인 절차의 `execution`에 정책을 고정하며, 새 절차 승인으로 변경할 수 있습니다.

## 코드 구조

```text
app/main.py        HTTP·WebSocket·인증·업로드
app/models.py      허용 명령과 입력 스키마
app/service.py     트랜잭션·중복 처리·백그라운드 작업·저장
app/engine.py      상태 전이·완료 조건·회차·복구 판정
app/adapters.py    실제·모의 장치, 모의 의도 해석, 시계 교체 경계
app/catalog.py     키트 절차·준비 항목·모의 정책
app/storage.py     SQLite·WAL·원자적 저장
scripts/demo.py    HTTP 전체 시연
scripts/backup.py  WAL을 반영한 SQLite 온라인 백업
deploy/            오렌지파이 실행 템플릿
contracts/         OpenAPI와 TypeScript 클라이언트
docs/              앱 계약·보드 배포·검증 결과
```

프론트엔드 연결의 구체적인 타입 차이·API 예시는 `docs/api-contract.md`, 보드 설치는 `docs/deployment.md`를 참고하세요.

## 검사와 데이터 보존

```sh
.venv/bin/pytest -q
.venv/bin/ruff check app tests scripts
.venv/bin/ruff format --check app tests scripts
.venv/bin/python scripts/backup.py /tmp/handson-backup.db
```

`uv.lock`은 개발 의존성까지, `requirements.txt`는 pip용 실행 의존성을 고정합니다. API·이벤트 계약을 바꾸면 OpenAPI와 앱 연동 문서도 갱신합니다. 생성 예시:

```sh
.venv/bin/python scripts/export_contract.py
```

DB에는 녹음 원본도 BLOB으로 보관합니다. 업로드 제한은 파일당 25MiB, HTTP 전체 요청은 추가 64KiB 여유를 둡니다. 파일명은 경로로 사용하지 않습니다. 현재 자동 삭제·만료는 없으므로 저장 공간과 녹음 보관 기간을 팀에서 관리해야 합니다. 백업 복원 시에는 서버를 종료하고 현재 DB를 먼저 보존한 뒤, DB·WAL 파일을 포함한 복원 절차를 `docs/deployment.md`대로 수행하세요.

이 서버는 **단일 worker·오렌지파이 한 대·키트 회로 한 개**를 기준으로 구현했습니다. SSH 종료 후 지속 실행·재부팅 자동 실행·마음AI 통합은 아직 검증 대상입니다.

측정 유효시간의 적용 버전과 AI 응답 대기시간 구분은 `docs/measurement-freshness.md`를 참고하세요.

## API-10 정리·제출 연동

새 앱은 세션 생성에 `workflowVersion:"2.0"`을 명시합니다. 측정 완료 → `awaitingCleanup` → 작업자 정리 확인 → `readyToSubmit` → `submitResult` 순서이며 제출 시 숙련자에게 공개합니다. 기존 앱·세션의 1.0 흐름은 유지합니다. 요청 예시와 오류·복귀 계약은 [정리·제출 가이드](docs/cleanup-submission.md)를 참고하세요.
