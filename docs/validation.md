# 하드웨어 연동 검증 기록

## 2026-11-23 실제 보드 · 사용자 실행 결과

직접 원격 계측한 결과가 아니라 사용자가 전달한 터미널 출력과 실물 관찰로 확인했습니다.

| 검증 | 확인 결과 |
|---|---|
| 초음파 단일 측정 | sudo로 42.9cm 확인 후 제한된 helper로 10.3cm 확인 |
| SPI 권한 | handson-hw 그룹 적용 후 일반 계정에서 3430 ADC / 2.764V 조회 |
| 실제 센서 API | dataOrigin=hardware, connection=connected, 두 센서 passed |
| 환경 변화 반영 | 거리 10.3→2.3cm, 조도 3426→1999 ADC, 전압 2.761→1.611V |
| 새 측정 | sampleSequence 4→5, 관측 시각 갱신 |
| API 시작·LED | 사전 점검 17.4cm / 3439 ADC, 사용자가 실제 점등 확인 |
| API 일시정지·LED | 사용자가 실제 소등 확인 |
| 테스트 세션 정리 | cancelled 확인, 측정 실험 완료 기록으로 처리하지 않음 |

LED 검증 세션: `session-4a6e240c02de4eb7acbc040bf300f142`. 당시 코드의 상위 세션·health·이벤트에 simulation 고정 표기가 남아 있었으며 실제 측정·actuator는 hardware였습니다. 이번 변경은 새 기록의 출처를 고치며 과거 데이터를 자동 수정하지 않습니다.

보드의 GPIO·SPI 접근 권한과 SQLite 쓰기 권한 문제를 해결한 후 검증했습니다. 조도는 ADC 원시값·전압이며 정확도 보정, 실제 lux 변환, 의료·작업 안전 기준 검증을 의미하지 않습니다.

## 이번 수정의 자동 검증

이번 수정에서 macOS·Python 3.13 기준 pytest **60개 통과**, Ruff 정적 검사·포맷 검사, 권한 스크립트 bash 문법 검사를 통과했습니다. TypeScript 타입 검사 도구는 현재 로컬에 없어 이번 변경에서 다시 실행하지 않았습니다.

실제 GPIO 없이 가짜 장치로 하드웨어 모드 상태·세션·이벤트·근거·결과·CSV 출처, 실패 시 오류 유지, 모드 변경 후 과거 기록 보존과 실행 차단, API LED 흐름과 관찰 미확인 시 정리, 기존 세션 보호를 검사합니다. 실물 검증을 대신하지 않습니다. 테스트 수·CI 결과는 PR Checks를 함께 확인합니다.

---

## 이전 기록: 2026-11-16 모의 모드


검증일: 2026-11-16 (Asia/Seoul). 자동 테스트는 macOS·CPython 3.13.5와 `uv.lock` 고정 의존성으로 실행했습니다. 이후 팀원이 전달한 터미널 결과로 Orange Pi 5 Plus에서 모의 센서 HTTP 시연 성공도 확인했습니다. 실제 GPIO·마음AI·Android 앱 통합은 아직 검증하지 않았습니다.

| 검사 | 결과 |
|---|---|
| `pytest -q` | **48 passed**, 17.06초 |
| `ruff check app tests scripts` | 통과 |
| `ruff format --check app tests scripts` | 통과, 19개 Python 파일 |
| TypeScript 클라이언트 strict 타입 검사 | 통과 (`es2022`, `dom`, bundler resolution) |
| 실제 Uvicorn HTTP 시연 | 통과. timeout→보류→복구→재측정→유효 3회 완료, 이벤트 43개 |
| Orange Pi 5 Plus 모의 시연 | 팀원 실행 결과 확인. completed, completedCycles=3, recovery=recovered, historyEvents=43 |
| OpenAPI 생성 | 통과. 세션·측정 응답 및 명령 입력 스키마 저장 |
| SQLite 온라인 백업 | 자동 테스트에서 세션 포함·무결성·덮어쓰기 차단 확인 |
| Linux·Python 3.11/3.13 CI | 두 환경 모두 Ruff·48개 테스트·OpenAPI 재생성 비교 통과 |

HTTP 시연은 `127.0.0.1:18080`의 임시 서버와 별도 `/tmp` DB에서 실행했고, 검증 후 서버를 종료했습니다. 프로젝트 기본 데이터 DB를 지우거나 사용자 장치를 변경하지 않았습니다. 저장된 OpenAPI는 `contracts/openapi.json`, 재현 스크립트는 `scripts/demo.py`입니다.

GitHub에 업로드한 `0487c20` 기준 [PR CI 실행 결과](https://github.com/HandsOn-ondevice/HandsOn-Backend/actions/runs/43827427577)에서 Python 3.11과 3.13 검증 성공을 확인했습니다. API PR에 커밋된 파일만 별도 폴더에 구성한 테스트도 48개 통과했습니다. 이후 커밋의 현재 결과는 해당 PR의 Checks를 확인합니다.

자동 시험에는 다음을 포함합니다.

- 정상 3회 측정과 명시적 사람 확인, 센서 근거·이벤트·결과 저장.
- 준비 중 센서 부재 허용과 측정 시작 차단.
- 미연결·timeout·오류·stale·frozen·범위 이탈·단위 오류·null·미래 시각 차단.
- 동일 수치의 새로운 관측은 정상 처리, 오래된 측정의 완료 요청은 보류.
- 실패한 회차 보존, 복구 실패 재시도, 복구 점검값의 완료 사용 금지, 별도 재측정.
- request ID 중복·내용 충돌·revision 충돌·동시 요청·회차/측정 ID 불일치.
- 점검 TTL, 일시정지 후 새 측정, 취소 뒤 늦은 비동기 결과 무시.
- 서버 종료·재시작과 점검 진행 중 재시작 후 보류·커서·기록 복원.
- heartbeat 만료와 백그라운드 작업 실패의 보류.
- 저장 실패의 트랜잭션 롤백, 마지막 LED 끄기 실패 시 완료 미확정.
- 인증·역할 권한, 클라이언트의 전체 승인 스냅샷 위조 입력 거절.
- 초안 미검토 승인 차단, 기준 검증, 승인 버전과 진행 세션 스냅샷 불변.
- 녹음 중복 업로드·빈 파일·형식·크기, 원본 조회, 명시적 모의 STT.
- WebSocket 인증·이벤트 재전송·heartbeat, 결과 검토·CSV/JSON 내보내기.

테스트 의존성의 Starlette TestClient에서 `httpx` 대신 `httpx2` 사용을 권장하는 deprecation 경고 1건이 있습니다. 테스트는 통과했으며 실제 서버 요청 실패는 아닙니다. 이 경고를 숨기지는 않았습니다.

확인된 보드 정보는 Orange Pi 5 Plus, 표시 메모리 약 16GB, Orange Pi 1.2.2 Jammy, Linux 6.1.99-rockchip-rk3588입니다. 기본 Python은 3.10.12였고, 안내한 별도 Python 환경 설치 후 모의 HTTP 시연이 성공했다는 결과를 받았습니다. 보드의 정확한 설치 Python 패치 버전과 48개 전체 테스트는 원격으로 다시 확인하지 않았습니다.

다음 실물 통합 검증은 별도로 필요합니다: 센서 핀맵·전압·실측 주기, LED 실제 적용, 마이크·스피커, 마음AI SDK, 실제 Android Repository 연결, 자동 실행·재부팅, 인터넷·개발 PC 없이 실행되는 설치 빌드.

## 2026-11-23 추가 네트워크 확인

맥북의 실행 도구에서 보드에 직접 HTTP 요청했습니다. localhost:8081의 일반 사전 요청은 200, Access-Control-Request-Private-Network: true를 포함한 동일 요청은 400 Disallowed CORS private-network로 재현됐습니다. 현재 실행 중인 서버의 health와 사용자가 전달한 프로필은 여전히 이전 simulation 고정 형식이었습니다. 이 재현은 로그의 모든 OPTIONS 400 원인을 확정하는 것은 아니며 실제 브라우저 헤더 확인이 추가로 필요할 수 있습니다.

허용 출처의 사설망 사전 요청을 지원하고, 알 수 없는 출처 거절·Bearer 인증 유지 회귀 검사를 추가했습니다. 수정된 코드의 보드 적용 후 실제 재검증은 남아 있습니다.

## 측정 유효시간 30초 변경

kit-distance@1.1.0을 신규 기본 절차로 추가하고 측정 유효시간을 30000ms로 변경했습니다. 1.0.0과 기존 세션 스냅샷은 보존합니다. 신규 버전 생성 시 기존 절차의 거리·밝기 등 기준도 유지합니다. AI 호출 자체의 타임아웃은 별도입니다.

로컬 Python 3.13에서 pytest 66개와 Ruff 검사·포맷 검사를 통과했습니다. 가짜 시계로 1.1.0의 6초·29초 후 완료 허용, 31초 후 거절, 1.0.0의 6초 후 거절, 재시작 시 기존 기록·조건 보존과 새 버전 중복 생성 방지를 검사했습니다. 30초 변경의 보드 적용·실제 AI 응답 지연 시연은 아직 남아 있습니다.
