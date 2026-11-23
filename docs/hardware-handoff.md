# 실제 보드 API 팀 인계

## 접속 정보

- 보드: Orange Pi 5 Plus 약 16GB, 공유기 LAN 연결.
- 같은 공유기의 앱·노트북: `http://192.168.1.2:8080/api/v1`. DHCP로 IP가 바뀌면 보드에서 재확인합니다.
- Swagger: `http://192.168.1.2:8080/docs`. 보드 서버가 실행 중이어야 합니다.
- Bearer 토큰은 백엔드 담당자에게 전달받습니다. 기본값은 개발용이며 실사용 인증 시스템이 아닙니다.
- 서버 경로: `/home/orangepi/handson/HandsOn-Backend-git`.

## 프론트엔드 담당

| 기능 | 경로·표시 |
|---|---|
| 모드·최근 점검 | `GET /system/health` |
| 거리·조도 | `GET /sensors/latest`, distance cm / lightRaw adc / voltage V |
| 세션 생성 | `POST /sessions`, kit-distance@1.1.0, 프로필 kit-distance-v1 |
| 작업 제어 | `POST /sessions/{id}/commands`, 새 requestId와 최신 revision |
| 상태 동기화 | GET polling 또는 `/ws/v1/sessions/{id}` |
| 연결 유지 | 활성 세션에 15초마다 heartbeat. GET만으로 갱신되지 않음 |
| LED | 별도 LED API 없음. running에서 켜짐, held·종료에서 꺼짐 |

`source: api`만으로 실측을 판단하지 않습니다. dataOrigin, 센서별 status, 값·단위·관측 시각을 함께 표시합니다. hardware여도 오류가 있을 수 있습니다. 조도는 lux가 아닌 ADC·회로 전압입니다.

현재 시연 조건은 거리 15~25cm, 밝기 1500 ADC 이상, 1조건×3회입니다. 정확도·작업 안전 기준으로 보정한 값이 아닙니다. 조건을 벗어나면 실행이 보류되고 LED가 꺼질 수 있습니다.

`contracts/handson-client.ts`는 simulation/hardware를 모두 표현합니다. 실제 앱의 Repository 연결과 화면 통합은 별도 작업입니다. 이 PR에서는 프론트엔드 파일을 수정하지 않았습니다.

## AI 담당

하드웨어 모드와 AI 연결은 별개입니다. 실제 마음AI STT/TTS는 미연결이고 명령 해석·절차 초안은 모의 구현입니다. voice/interpret는 텍스트를 받아 후보만 반환하며 executed=false입니다. 사람 확인 후 정형 commands API로 실행해야 합니다. STT·초안 fixture는 hardware에서도 simulation 출처를 유지합니다.

## 보드 담당

초음파 TRIG wPi 5 / ECHO wPi 7, LED wPi 8. 권한은 `scripts/setup_hardware_access.sh`, 설치·DB 권한은 `docs/deployment.md`를 참고합니다. 외부 `hardware/tests`의 원본·빌드 방법은 별도로 보존해야 합니다. `.venv`, 실행 DB, 녹음, 비밀 환경변수는 Git에 올리지 않습니다.

## 상태 표시와 기록 해석

2026-11-23 사용자 관찰로 실제 센서값 변화와 API LED 점등·소등을 확인했습니다. `docs/validation.md`에 기록했습니다. 자동 테스트는 가짜 장치를 사용하므로 실물 검증을 대신하지 않습니다.

health.components.sensor는 마지막 읽기 결과입니다. 시작 직후 hardware:not_checked, 두 센서 정상 응답 후 hardware:ready, 센서 오류 시 hardware:error입니다. health 자체는 GPIO를 읽지 않습니다. lastSensorCheckAt과 최신 센서 조회를 함께 확인합니다. ready는 시연 조건 통과나 지속 연결을 보장하지 않습니다.

hardwareVerified=false는 실제 LED 관찰 결과를 API에 저장하는 기능이 없어 유지되는 호환 필드입니다. hardwareVerification=manual-verification-not-tracked-by-api가 이 한계를 명시합니다. 하드웨어 모드가 꺼졌다는 뜻은 아닙니다.

과거 기록은 현재 서버 모드로 재분류하지 않습니다. 과거 결과의 출처는 해당 세션·reading에서 확인합니다. 승인 절차의 dataOrigin=simulation은 초기 모의 템플릿 출처로 세션 측정값 출처와 별개입니다. 기존 버전에서 잘못 고정된 상위 simulation 표기를 일괄 수정하지 않습니다.

## 웹 인증·CORS 오류 구분

프론트 웹 `http://localhost:8081`은 기본 허용 출처입니다. 사설망 사전 요청 헤더가 있는 경우에도 명시된 출처에서만 보드 접근을 허용합니다. 허용하지 않은 출처·헤더·메서드는 계속 거절합니다. 브라우저 자체의 로컬 네트워크 접근 권한도 별개입니다.

- GET 401: Authorization 헤더가 없거나 토큰이 다릅니다. 연구생에는 `Bearer demo-operator-token`, 숙련자에는 `Bearer demo-expert-token`을 사용합니다(서버 토큰을 바꾼 경우 설정값 사용).
- 역할 선택만으로 서버 인증되지 않습니다. 각 요청에 헤더를 추가합니다. 연구생·숙련자 전용 API에 다른 역할 토큰을 쓰면 403입니다.
- OPTIONS 400: 응답 본문의 Disallowed CORS origin / headers / method / private-network를 확인합니다. 요청자 IP만으로 Origin을 판단하지 않습니다.
- Swagger의 개별 API Try it out에서 authorization 필드에 `Bearer ...` 전체를 입력합니다.

```sh
curl -i -X OPTIONS http://192.168.1.2:8080/api/v1/work-profiles \
  -H 'Origin: http://localhost:8081' \
  -H 'Access-Control-Request-Method: GET' \
  -H 'Access-Control-Request-Headers: authorization,content-type' \
  -H 'Access-Control-Request-Private-Network: true'
```

새 코드 적용 후 200과 Access-Control-Allow-Private-Network: true가 예상됩니다. 코드·브랜치가 같아도 서버를 재시작하지 않으면 이전 설정으로 동작합니다.

측정 유효시간은 새 절차 1.1.0에서 30초입니다. 1.0.0으로 생성한 기존 세션은 5초를 유지하므로 프론트엔드·AI에서 승인 버전을 다시 조회하고 새 세션을 생성합니다. `measurement-freshness.md` 참고.
