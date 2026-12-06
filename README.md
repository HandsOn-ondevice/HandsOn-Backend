<div align="center">
  <img src="docs/readme/handson-logo.png" alt="HandsOn 로고" width="128" />

  <h1>HandsOn · Backend</h1>
  <p><strong>말로 남긴 실험 절차를, 센서 근거가 있는 실행 기록으로</strong></p>
  <p>숙련자의 실험 노하우를 승인된 절차로 만들고<br />연구생의 준비부터 결과 제출까지 안내하는 실험 지원 시스템입니다.</p>
  <p>
    <img src="https://img.shields.io/badge/Python-3.11%2B-306998?style=flat-square" alt="Python 3.11 이상" />
    <img src="https://img.shields.io/badge/FastAPI-009688?style=flat-square" alt="FastAPI" />
    <img src="https://img.shields.io/badge/SQLite-WAL-003B57?style=flat-square" alt="SQLite WAL" />
    <img src="https://img.shields.io/badge/Orange%20Pi-5%20Plus-E67824?style=flat-square" alt="Orange Pi 5 Plus" />
  </p>
  <p>
    <a href="#service">서비스 소개</a> · <a href="#workflow">주요 기능</a> · <a href="#screens">서비스 화면</a> · <a href="#backend">기술 스택</a> · <a href="#start">실행 방법</a> · <a href="#team">팀 기여</a>
  </p>
</div>

<a name="service"></a>

## 서비스 소개

**숙련자가 설명한 실험을, 처음 수행하는 연구생도 같은 순서와 기준으로 진행할 수 있을까요?**

HandsOn은 숙련자의 음성 설명을 검토 가능한 절차 초안으로 정리합니다. 숙련자가 준비물, 주의사항, 실험 순서와 측정 기준을 확인해 승인하면 연구생 앱에서 그 버전으로 실험을 시작할 수 있습니다. 백엔드는 오렌지파이의 센서값과 작업자의 확인을 기록해, 숙련자가 제출된 결과와 그 근거를 함께 검토할 수 있게 합니다.

| 숙련자 | 연구생 | 오렌지파이 백엔드 |
| --- | --- | --- |
| 절차를 설명·검토·승인하고 제출 결과를 확인합니다. | 준비물을 확인하고 절차에 따라 측정·정리·제출합니다. | 거리·조도를 확인하고 LED를 제어하며 실험 상태와 근거를 저장합니다. |

[모바일 앱 · HandsOn Frontend](https://github.com/HandsOn-ondevice/HandsOn-Frontend) · [온디바이스 AI · HandsOn AI](https://github.com/HandsOn-ondevice/HandsOn-AI)

<a name="workflow"></a>

## 주요 기능

### 음성 설명을 승인 절차로

녹음을 전사하고 숙련자가 확인한 원문으로 초안을 만듭니다. 숙련자가 제목, 준비물, 주의사항, 단계, 실행 기준을 검토해 승인하면 고정된 절차 버전이 발행됩니다. 진행 중인 세션은 시작 당시의 버전을 사용합니다.

### 점검과 측정을 회차별로 안내

연구생의 준비 확인과 서버의 장치 점검을 거쳐 실험을 시작합니다. 백엔드는 초음파 거리와 조도 ADC 값을 읽고 승인 기준, 단위, 측정 시각을 검사합니다. 음성 명령은 후보로 표시되고 작업자가 확인한 뒤 실행합니다.

### 센서 오류를 보류하고 같은 회차에서 복구

센서 응답이 없거나 기준을 벗어나면 보류 이유를 기록합니다. 연구생은 점검과 재측정을 거쳐 같은 회차에서 이어갑니다. 센서 관측값과 작업자의 완료 확인은 각각의 근거로 저장됩니다.

### 결과 제출과 검토

연구생은 마지막 회차를 완료한 뒤 장치를 정리하고 결과를 제출합니다. 숙련자는 제출 결과와 보류·재측정 이력을 조회하고 검토 의견을 남길 수 있습니다. 세션 이력은 JSON 또는 CSV로 내보낼 수 있습니다.

<a name="screens"></a>

## 서비스 화면

<table>
  <thead>
    <tr>
      <th width="33%">숙련자 홈</th>
      <th width="33%">연구생 실험 실행</th>
      <th width="33%">숙련자 결과 검토</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td align="center" valign="top"><img src="docs/readme/expert-home.png" width="220" alt="음성으로 새 절차를 만들고 검토할 항목을 확인하는 숙련자 홈" /></td>
      <td align="center" valign="top"><img src="docs/readme/session-execution.png" width="220" alt="현재 회차, 센서값, 음성 안내를 표시하는 실험 실행 화면" /></td>
      <td align="center" valign="top"><img src="docs/readme/result-review.png" width="220" alt="보류 사유와 재측정 근거를 표시하는 결과 검토 화면" /></td>
    </tr>
  </tbody>
</table>

프론트엔드 검증용 합성 데이터로 촬영한 화면입니다. 화면의 LED 실험과 센서 단위는 예시이며, 보드의 기본 실험은 초음파 거리(cm)와 조도(ADC)를 사용합니다. [프론트엔드 화면 검증 기록](https://github.com/HandsOn-ondevice/HandsOn-Frontend/tree/main/docs/validation)

<a name="backend"></a>

## 백엔드 기술 스택

| 영역 | 기술과 역할 |
| --- | --- |
| API | Python 3.11+, FastAPI, Pydantic · REST API, WebSocket, 입력 검증 |
| 상태·저장 | SQLite WAL · 절차 버전, 센서 근거, 세션 이벤트, 결과 및 녹음 원본 |
| 권한 | 역할별 Bearer 토큰 · 연구생과 숙련자 API 권한 |
| 보드·AI | Orange Pi 5 Plus · 초음파, 조도 ADC, GPIO LED · 보드 STT, 명령 후보 해석, TTS, 절차 초안 어댑터 |
| 실행·검증 | Uvicorn 단일 worker, systemd, uv · pytest, Ruff, GitHub Actions |
| 앱 계약 | Swagger UI, OpenAPI, TypeScript 예제 클라이언트 |

프론트엔드는 HTTP와 WebSocket으로 세션을 조회하고 명령을 보냅니다. 백엔드는 상태 전이, 센서 기준, 요청 중복을 검사하고 SQLite에 기록합니다. 보드 음성 서비스는 설정에 따라 연결하며, 승인과 실행은 사용자의 확인을 거칩니다.

<details>
<summary><strong>코드 구성과 연동 문서</strong></summary>

```text
app/main.py, models.py             HTTP · WebSocket · 요청 스키마
app/engine.py, resumption.py       측정 · 보류 · 재개 규칙
app/cleanup.py                     정리 · 결과 제출
app/service.py, storage.py         비동기 작업 · SQLite 저장
app/adapters.py, scripted_demo.py  센서 · GPIO · 음성 서비스 · 시연 모드
contracts/                        OpenAPI · TypeScript 클라이언트
tests/                            API · 상태 전이 · 보드 어댑터 검증
```

- [OpenAPI와 TypeScript 클라이언트](https://github.com/HandsOn-ondevice/HandsOn-Backend/tree/cfb0d33781a7a6e4ee72f8f5ac5d0dcd5d7f417b/contracts)
- [앱 API 계약](https://github.com/HandsOn-ondevice/HandsOn-Backend/blob/cfb0d33781a7a6e4ee72f8f5ac5d0dcd5d7f417b/docs/api-contract.md)
- [보드 설치·배포·백업](https://github.com/HandsOn-ondevice/HandsOn-Backend/blob/36cf417e849d0673b03cd6b7edb4cd81a971dd5b/docs/deployment.md)
- [AI 연동 계약](https://github.com/HandsOn-ondevice/HandsOn-Backend/blob/36cf417e849d0673b03cd6b7edb4cd81a971dd5b/docs/ai-integration-audit.md)
- [실제 보드 검증 기록](https://github.com/HandsOn-ondevice/HandsOn-Backend/blob/36cf417e849d0673b03cd6b7edb4cd81a971dd5b/docs/validation.md)

</details>

<a name="start"></a>

## 로컬에서 실행하기

팀이 통합한 실행 코드 기준입니다. Python 3.11 이상과 uv를 사용합니다. 승인 절차의 단계별 실행을 포함한 후속 변경은 [시연 흐름 PR #32](https://github.com/HandsOn-ondevice/HandsOn-Backend/pull/32)에서 확인할 수 있습니다.

```sh
git clone --branch suhhee/feat-simulation-api https://github.com/HandsOn-ondevice/HandsOn-Backend.git
cd HandsOn-Backend
uv sync --frozen
uv run --frozen uvicorn app.main:app --host 127.0.0.1 --port 8080 --workers 1
```

기본 설정은 모의 센서 모드입니다. 서버가 실행된 상태에서 다른 터미널로 `uv run --frozen python scripts/demo.py`를 실행하면 준비, 점검, 센서 타임아웃, 복구 및 3회 측정을 HTTP로 재현합니다. [Swagger UI](http://127.0.0.1:8080/docs) · [상태 조회](http://127.0.0.1:8080/api/v1/system/health)

<details>
<summary><strong>실행 모드와 개발 정보</strong></summary>

| 모드 | 센서와 LED |
| --- | --- |
| `HANDSON_MODE=simulation` | 모의 센서와 LED |
| `HANDSON_MODE=hardware` | 보드의 거리·조도 센서와 GPIO LED |
| `HANDSON_DEMO_SCENARIO=sensor-node-v1` | 대본용 모의 센서·전사·초안. hardware 모드에서 LED는 실제 GPIO 사용 |

실습용 Bearer 토큰, LAN·CORS 설정, 테스트와 백업 명령은 개발 가이드에서 확인할 수 있습니다. [개발 가이드](https://github.com/HandsOn-ondevice/HandsOn-Backend/blob/cfb0d33781a7a6e4ee72f8f5ac5d0dcd5d7f417b/README.md) · [대본 시연](https://github.com/HandsOn-ondevice/HandsOn-Backend/blob/36cf417e849d0673b03cd6b7edb4cd81a971dd5b/docs/scripted-demo.md)

</details>

<a name="team"></a>

## 백엔드 팀 기여

| GitHub | 주요 기여 |
| --- | --- |
| [@Kimsuhhee04](https://github.com/Kimsuhhee04) | 상태 전이·세션 API, 복구·정리·제출, 앱 연동과 배포 |
| [@hyesngy](https://github.com/hyesngy) | 온디바이스 명령 해석, STT·TTS, 초안 구조화 |
| [@yurnnseo](https://github.com/yurnnseo) | 오렌지파이 센서·LED, 하드웨어 응답 계약 |

[백엔드 통합 PR 기록](https://github.com/HandsOn-ondevice/HandsOn-Backend/pulls?q=is%3Apr+is%3Amerged)
