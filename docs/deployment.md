# 오렌지파이 배포와 실제 장치 인계

사용자가 전달한 접속 로그로 Orange Pi 5 Plus, 표시 메모리 약 16GB, Orange Pi 1.2.2 Jammy와 Linux 6.1.99-rockchip-rk3588을 확인했습니다. 보드에서 모의 HTTP 시연이 완료된 결과도 받았습니다. 저장매체 종류·센서 모델·저항값·실제 GPIO는 아직 확인하지 않았습니다. 라즈베리파이 키트 부품을 사용하며, 실제 센서·AI 대신 모의 어댑터로 실행하는 상태입니다.

## 개발 PC

본인은 맥북 에어에서 API·규칙·DB를 개발하고, 친구는 그램을 통해 보드·회로·오디오를 준비합니다. 보드↔ipTIME 공유기는 지급 랜케이블, 노트북·앱↔공유기는 Wi-Fi입니다. 맥북에서 보드로 직접 USB를 연결할 필요는 없습니다. SSH와 파일 전송은 OS 부팅·네트워크·SSH 서버가 준비된 뒤 가능합니다. 최초 OS 설치에 저장장치·리더·콘솔이 필요한지는 지급 상태를 확인합니다.

다른 집 등 서로 다른 네트워크에서는 사설 IP로 바로 접속할 수 없으므로 본인은 로컬 simulation으로 개발하고, 같은 LAN에서 실제 보드와 통합합니다.

## 보드 설치

1. 친구·AI 담당과 실제 모델용 OS·커널·AI 런타임 호환 조건을 확인합니다.
2. 보드 계정·네트워크·SSH·전원·저장장치를 준비합니다.
3. 소스를 원하는 작업 경로로 복사/체크아웃합니다. 맥북 `.venv`와 개발 DB를 무심코 복사하지 않습니다.
4. 보드 Python 3.11 이상에서 `.venv`를 만들고 `pip install -r requirements.txt` 또는 `uv sync --frozen --no-dev`를 실행합니다.
5. `HANDSON_MODE=simulation`으로 기초 서버를 실행해 health와 `scripts/demo.py`를 확인합니다.
6. 실제 장치 드라이버는 아래 경계를 구현한 뒤 별도 통합합니다. 미구현 `hardware` 모드를 켜서 가동된 것처럼 표시하지 않습니다.

실행 명령은 README와 같습니다. 단일 worker를 사용합니다. 동시에 여러 서버를 같은 DB·GPIO·회로에 붙이는 구성은 지원 범위가 아닙니다.

## systemd 템플릿

`deploy/handson.service`는 **실행 가능한 보드에서 경로·계정을 확인한 후 설치할 템플릿**입니다. 이 작업에서 사용자 컴퓨터나 보드의 서비스를 등록하지 않았습니다.

- 템플릿 계정: `handson`
- 코드: `/opt/handson/HandsOn-Backend`
- 환경 파일: `/etc/handson/handson.env` (해당 서비스 계정만 읽도록 관리)
- 데이터: 환경 파일에 `HANDSON_DATA_DIR=/var/lib/handson` 지정
- 필수 설정: 서로 다른 역할 토큰, `HANDSON_MODE=simulation`, 허용 웹 origin
- 선택 설정: 음성 해석에 보드 AI를 쓰려면 `HANDSON_AGENT_URL=http://127.0.0.1:8767`, `HANDSON_AGENT_TOKEN_FILE=<에이전트 토큰 파일>`. 에이전트 서비스(`handson-agent.service`)가 먼저 떠 있어야 하며, 꺼져 있으면 fixture 규칙으로 응답합니다.
- 설치 후 확인: `systemctl status handson`, `journalctl -u handson`, 실제 주소 health

서비스는 API 8080을 LAN에서 받도록 되어 있습니다. 데이터 디렉터리에 서비스 계정의 쓰기 권한이 필요합니다. 맥북·그램의 SSH를 끊어도 계속 실행되는지, 재부팅 시 미종료 세션이 held로 나오는지 실보드에서 확인해야 합니다. 개발용 `--reload`는 이 서비스에 사용하지 않습니다.

## 교체할 어댑터

| 경계 | 현재 | 실제 통합 때 필요한 일 |
|---|---|---|
| `Device.read(config, clock, sequence)` | SimulatedDevice가 진단 보고서 생성 | 실제 센서 ID·단위·관측 시각·오류·새 sequence 제공 |
| `Device.set_led(state, config)` | 모의 on/off·실패 | 허용된 LED 목표 상태 적용·성공/불명 구분 |
| `Clock` | UTC·monotonic·부팅 ID | 같은 기준을 사용해 캐시 새 시각 위조 방지 |
| `SimulatedIntents.interpret(text)` | 제한된 fixture 문장 매칭 | AI 담당의 모델 호출·입출력 검증·deadline·취소 처리 |
| `Service.transcribe` | 명시적 fixture 텍스트만 반환 | 마음AI SDK·실제 오디오 변환·작업 상태·오류 처리 |
| `/speech` | 미연결 503 | TTS 합성 결과·재생 어댑터·자기 음성 재인식 방지 |

실장비를 넣을 때는 Settings의 모드 검증, 데이터 출처 필드, 작업 스케줄러의 드라이버 호출 경계도 함께 바꿉니다. 느린 GPIO·AI 호출은 이벤트 루프·DB 트랜잭션 안에서 블로킹하지 않도록 분리하고, 결과 적용 전 작업 ID·현재 커서를 재검증해야 합니다. 이 릴리스는 외부 호출이 없는 simulation만 지원하므로 실제 타이밍·스레드·전압·AI 성능을 보장하지 않습니다.

실제 장치 명령과 SQLite 커밋은 하나의 물리적 트랜잭션이 될 수 없습니다. 적용 요청/응답/불명 상태를 기록하고 불명확한 제어를 재시작 시 자동 재전송하지 않는 정책이 필요합니다. 현재 모의 LED는 트랜잭션 안에서 상태를 저장하며 적용 실패를 주입할 수 있습니다.

## 백업·복원

`scripts/backup.py <새 백업 경로> --source <실제 DB 경로>`는 SQLite backup API를 사용합니다. 서버가 켜져 있어도 커밋된 WAL 내용을 포함하며 무결성 검사를 합니다. 이미 있는 백업 파일에는 덮어쓰지 않습니다. 녹음 BLOB·절차·세션·이벤트·중복 요청 결과가 같은 DB에 들어 있습니다.

복원은 서버를 먼저 종료한 뒤 진행합니다. 기존 DB와 `-wal`, `-shm`을 포함한 데이터 디렉터리를 별도 위치에 보존하고, 깨끗한 대상 디렉터리에 검증한 백업을 `handson.db` 이름으로 놓습니다. 예전 WAL 파일과 새 백업 DB를 혼합하지 않습니다. 소유·쓰기 권한을 확인한 후 서버를 시작하면 미종료 세션은 보류로 복원됩니다. 기존 저장소를 삭제하는 자동 복원 스크립트는 제공하지 않습니다.
