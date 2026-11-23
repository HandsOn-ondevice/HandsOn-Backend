# 오렌지파이 배포와 하드웨어 권한

확인 보드: Orange Pi 5 Plus 약 16GB, Orange Pi 1.2.2 Jammy, Linux 6.1.99-rockchip-rk3588. 기본 Python 3.10과 별도로 uv의 Python 3.13 환경을 사용합니다. 보드는 공유기 LAN, 노트북·앱은 같은 공유기에 연결합니다.

## 실행 경로와 외부 의존성

현재 서버는 `/home/orangepi/handson/HandsOn-Backend-git`에서 실행합니다. 옛 배포 폴더 `HandsOn-Backend`와 구분합니다. `.venv`는 보드에서 생성하며 Mac의 가상환경을 복사하지 않습니다.

다음 측정 파일은 보드 담당자가 별도 설치한 것으로, 현재 이 저장소에는 원본 소스와 빌드 절차가 포함되지 않습니다. 새 보드에서는 저장소 복제만으로 hardware 모드를 사용할 수 없습니다. 보드 담당자와 원본을 별도 보존해야 합니다.

| 파일 | 역할 |
|---|---|
| `~/handson/hardware/tests/ultrasonic_once` | wiringOP 기반 초음파 단일 측정 |
| `~/handson/hardware/tests/ultrasonic_once.c` | 보드에 보관된 원본, TRIG wPi 5 / ECHO wPi 7 |
| `~/handson/hardware/tests/ldr_once.py` | `/usr/bin/python3`, spidev, SPI 0.0, ADC·전압 출력 |
| `/usr/bin/gpio` | LED wPi 8 제어. 확인 보드에서는 root 소유 setuid 실행 파일 |

초음파 TRIG는 물리 11번, ECHO는 13번, LED는 15번입니다. 예전 LED 실습의 wPi 5는 지금 TRIG이므로 과거 배선으로 되돌리지 않습니다. ECHO에는 3.3V 입력 보호가 필요합니다. 조도 원시값은 lux가 아닙니다.

## 최초 설치와 권한

보드 SSH에서 실제 Git 폴더로 이동합니다. 다른 서버·센서 테스트는 종료합니다.

```sh
cd /home/orangepi/handson/HandsOn-Backend-git
~/.local/bin/uv sync --frozen --no-dev --python 3.13
bash scripts/setup_hardware_access.sh "$PWD"
```

이 스크립트는 orangepi 계정에서 실행합니다. 기존 설정과 helper는 날짜가 붙은 백업으로 보존합니다. 소스·DB 내용은 바꾸지 않습니다.

- root 소유 측정 파일: `/usr/local/libexec/handson/ultrasonic_once`.
- sudoers: 이 파일만 인자 없이 `sudo -n` 실행을 허용합니다. 설치 전 문법 검사합니다.
- SPI: `/dev/spidev0.0`만 handson-hw 그룹·0660 권한, 재부팅용 udev 규칙을 설정합니다.
- 초음파 바이너리·의존 라이브러리는 신뢰하는 학교·팀 코드여야 합니다. 바이너리 갱신 시 설치 스크립트를 다시 실행합니다.

`exit` 후 SSH 재접속으로 새 그룹을 적용합니다. API 서버를 종료한 상태에서 확인합니다.

```sh
id
sudo -n /usr/local/libexec/handson/ultrasonic_once
/usr/bin/python3 ~/handson/hardware/tests/ldr_once.py
```

초음파는 거리 숫자(cm), 조도는 `ADC,전압`을 출력합니다. API는 `aa`, `bb` 같은 초음파 부가 출력을 건너뜁니다. 실제 오류를 모의값으로 대체하지 않습니다. `/dev/mem` 권한 확대나 API 전체 root 실행은 필요하지 않습니다.

## DB 쓰기 권한 오류

`attempt to write a readonly database`이면 서버를 종료하고 실제 저장 폴더·DB·WAL·SHM 소유권을 확인합니다. 데이터는 지우지 않습니다.

```sh
cd /home/orangepi/handson/HandsOn-Backend-git
handson_db_dir="${HANDSON_DATA_DIR:-./data}"
ls -ld "$handson_db_dir"
sudo find "$handson_db_dir" -maxdepth 1 -type f -name 'handson.db*' -ls
# root 소유 등으로 orangepi가 쓸 수 없는 경우에만 적용
sudo chown orangepi:orangepi "$handson_db_dir"
sudo chmod u+rwx "$handson_db_dir"
sudo find "$handson_db_dir" -maxdepth 1 -type f -name 'handson.db*' -exec chown orangepi:orangepi {} +
sudo find "$handson_db_dir" -maxdepth 1 -type f -name 'handson.db*' -exec chmod u+rw {} +
```

## 실행 위치 구분

현재 운영 보드는 사용자 서비스 `handson-backend.service`로 자동 실행됩니다. **보드 SSH 터미널**에서 상태·로그·재시작을 관리합니다. uvicorn을 직접 실행하거나 같은 회로에 별도 서버·측정 프로그램을 동시에 실행하지 않습니다.

```sh
cd /home/orangepi/handson/HandsOn-Backend-git
systemctl --user status handson-backend.service --no-pager
journalctl --user -u handson-backend.service -n 50 --no-pager
# 코드·설정 변경 후 진행 중인 실험이 없을 때만 재시작
systemctl --user restart handson-backend.service
```

**맥북 로컬 터미널**에서 API를 확인합니다. 토큰은 서버 설정에 맞춥니다. LED 스크립트는 맥북 저장소 루트에서 실행합니다.

```sh
curl -sS -H 'Authorization: Bearer demo-operator-token' \
  http://192.168.1.2:8080/api/v1/sensors/latest | python3 -m json.tool
python3 scripts/check_hardware_led.py --url http://192.168.1.2:8080
```

LED 검증은 새 세션에서 준비 확인→점검→시작(점등)→일시정지(소등)→취소로 진행합니다. 약 20cm에 물체를 두고 조도 센서를 가리지 않습니다. 기존 진행 세션이 있으면 중단하고, 실제 LED 관찰을 입력해야 성공으로 기록합니다. 실패·중단 시 자신이 만든 세션만 취소를 시도합니다. 취소 실패 시 서버를 종료하고 해당 세션과 실물 LED를 확인합니다.

`scripts/demo.py`는 simulation 전용입니다. hardware에서는 `/simulation` 설정 변경을 409로 차단합니다.

## 보드 AI 음성 해석·녹음 전사 (선택)

`voice/interpret`에 같은 보드의 명령 해석 에이전트(HandsOn-AI `handson-agent.service`, `127.0.0.1:8767`)를 쓰려면 `HANDSON_AGENT_URL`·`HANDSON_AGENT_TOKEN_FILE`을 더합니다. 에이전트가 꺼져 있거나 응답이 잘못되면 fixture 규칙으로 응답합니다. `/transcriptions`에 보드 STT(HandsOn-AI `handson-stt.service`, `127.0.0.1:8768`)를 쓰려면 `HANDSON_STT_URL`·`HANDSON_STT_TOKEN_FILE`을 더합니다. STT가 꺼져 있으면 `503 STT_UNAVAILABLE`로 재시도를 안내합니다. `/speech` 안내 음성에 보드 TTS를 쓰려면 `HANDSON_TTS_URL`·`HANDSON_TTS_TOKEN_FILE`을 더합니다(같은 음성 서비스, 8768). 앱 녹음(M4A)을 받으려면 보드에 PyAV(`python3 -m pip install --user av`) 또는 ffmpeg가 필요합니다.

기존 보드 `.env`의 설정 예시입니다. 실제 토큰 값은 출력하거나 공유하지 않습니다. 서비스가 이 파일을 읽으며, 변경 후에는 위 사용자 서비스를 재시작합니다.

```dotenv
HANDSON_MODE=hardware
HANDSON_AGENT_URL=http://127.0.0.1:8767
HANDSON_AGENT_TOKEN_FILE=/home/orangepi/handson/HandsOn_OrangePi_Starter_20261113/hands_on_agent_service/runtime/app_token.txt
HANDSON_STT_URL=http://127.0.0.1:8768
HANDSON_STT_TOKEN_FILE=/home/orangepi/handson/HandsOn_OrangePi_Starter_20261113/hands_on_agent_service/runtime/app_token.txt
HANDSON_TTS_URL=http://127.0.0.1:8768
HANDSON_TTS_TOKEN_FILE=/home/orangepi/handson/HandsOn_OrangePi_Starter_20261113/hands_on_agent_service/runtime/app_token.txt
```

## 보드 업데이트

서버를 종료한 뒤 `git status --short --branch`, `git diff`로 보드의 수정 사항을 확인합니다. 이번 권한 설정 때 수동 수정한 `app/adapters.py`는 새 코드에 포함되므로 백업·stash로 보존한 다음 수정 브랜치를 체크아웃합니다. 다른 미커밋 변경이 있으면 담당자와 확인하여 함께 보존합니다. 강제 reset이나 DB 삭제는 필요하지 않습니다.

같은 Git 폴더와 데이터 경로를 유지합니다. 모드가 다른 과거 미종료 세션은 이어서 실행하지 않고 취소하거나 원래 모드에서 진행합니다. 과거 기록을 새 출처로 자동 변경하지 않습니다. 예전 hardware 코드가 상위 세션·이벤트에 simulation을 고정 기록한 경우 하위 센서·actuator 출처와 수동 검증 기록을 함께 봅니다.

## 백업·자동 실행

`scripts/backup.py <새 백업 경로> --source <실제 DB 경로>`는 SQLite 온라인 백업 API를 사용하며 기존 백업에 덮어쓰지 않습니다. 수동 복원은 서버 종료 후 현재 DB·WAL을 일관되게 보존한 다음 수행합니다.

현재 운영 보드는 팀원이 등록한 사용자 서비스 `handson-backend.service`를 사용합니다. 설정은 `~/handson/HandsOn-Backend-git/.env`입니다. 팀원에게 자동 실행·실제 STT 동작 확인을 인계받았으며 이 변경에서 서비스 등록이나 재부팅 검증을 다시 수행하지 않았습니다. `deploy/handson.service`는 별도 설치용 템플릿이므로 운영 보드에 중복 설치하지 않습니다. 그룹 변경 후에는 기존 사용자 서비스를 재시작해야 합니다.

## 프론트 개발 포트 8094·9325 CORS

코드 기본값과 .env.example은 localhost 및 127.0.0.1의 HTTP 8094·9325 origin을 허용합니다. 기존 .env에 HANDSON_CORS_ORIGINS가 있으면 그 값이 우선하므로 운영 보드는 다음 스크립트로 기존 주소를 보존하며 추가합니다. 백업은 .env.cors-backup-* (0600)이며 다른 설정을 출력하지 않습니다.

```sh
cd /home/orangepi/handson/HandsOn-Backend-git
.venv/bin/python scripts/add_frontend_cors.py --env-file .env
# 진행 중인 실험이 없을 때
systemctl --user restart handson-backend.service
```

Python 3.11 이상인 백엔드 가상환경으로 실행합니다. 코드 반영 전에도 스크립트만 전달해 같은 방식으로 .env를 갱신할 수 있습니다. 백엔드 수신 포트는 8080 그대로이며 8094·9325 서버를 보드에서 추가로 띄우지 않습니다. 프론트가 localhost가 아닌 LAN IP/다른 호스트명으로 열리면 해당 정확한 origin도 HANDSON_CORS_ORIGINS에 추가해야 합니다. Bearer 인증은 계속 필요합니다.
