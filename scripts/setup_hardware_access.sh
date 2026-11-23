#!/usr/bin/env bash
# Orange Pi 전용. orangepi 계정에서 실행하며 필요한 시스템 변경만 sudo로 수행합니다.
set -euo pipefail

if [[ $(uname -s) != Linux || $(id -un) != orangepi ]]; then
  printf '%s\n' '오렌지파이에 SSH로 접속한 orangepi 계정에서 실행하세요.' >&2
  exit 1
fi

backend=${1:-/home/orangepi/handson/HandsOn-Backend-git}
[[ $backend == /* ]] || { printf '%s\n' '백엔드 절대 경로를 전달하세요.' >&2; exit 1; }
sensor_bin=$(dirname "$backend")/hardware/tests/ultrasonic_once
helper_dir=/usr/local/libexec/handson
helper=$helper_dir/ultrasonic_once
rule=/etc/udev/rules.d/99-handson-spi.rules
policy=/etc/sudoers.d/handson-ultrasonic
stamp=$(date +%Y%m%d-%H%M%S)-$$

for required in "$backend/app/adapters.py" "$backend/.venv/bin/uvicorn" "$sensor_bin" "$(dirname "$backend")/hardware/tests/ldr_once.py"; do
  [[ -f $required ]] || { printf '필수 파일 없음: %s\n' "$required" >&2; exit 1; }
done
[[ -c /dev/spidev0.0 ]] || { printf '%s\n' '/dev/spidev0.0 장치가 없습니다.' >&2; exit 1; }

# 이 저장소의 HardwareDevice는 아래 root 소유 측정 프로그램을 호출합니다.
temp_dir=$(mktemp -d)
trap 'rm -rf -- "$temp_dir"' EXIT
printf '%s\n' 'orangepi ALL=(root) NOPASSWD: /usr/local/libexec/handson/ultrasonic_once ""' > "$temp_dir/policy"
printf '%s\n' 'SUBSYSTEM=="spidev", KERNEL=="spidev0.0", GROUP="handson-hw", MODE="0660"' > "$temp_dir/rule"

sudo -v
sudo visudo -cf "$temp_dir/policy"

# 기존 설정은 덮어쓰기 전에 보존합니다.
for existing in "$rule" "$policy" "$helper"; do
  if sudo test -e "$existing"; then
    sudo cp -p -- "$existing" "$existing.backup-$stamp"
  fi
done

# root 소유의 전용 바이너리만 무인 실행을 허용합니다. 원본 소스는 그대로 보존합니다.
sudo install -d -o root -g root -m 0755 "$helper_dir"
sudo install -o root -g root -m 0755 "$sensor_bin" "$helper"
sudo install -o root -g root -m 0440 "$temp_dir/policy" "$policy"
sudo visudo -cf "$policy"

# SPI는 현재 사용하는 단일 장치에만 전용 그룹의 읽기/쓰기를 허용합니다.
sudo groupadd -f handson-hw
sudo usermod -a -G handson-hw orangepi
sudo install -o root -g root -m 0644 "$temp_dir/rule" "$rule"
sudo udevadm control --reload-rules
sudo chgrp handson-hw /dev/spidev0.0
sudo chmod 0660 /dev/spidev0.0

printf '\n%s\n' '설정 완료. 기존 SSH 연결에서 exit 후 다시 접속해야 새 그룹이 적용됩니다.'
printf '%s\n' '재접속 후 id, sudo -n /usr/local/libexec/handson/ultrasonic_once, /usr/bin/python3 ~/handson/hardware/tests/ldr_once.py 를 확인하세요.'
printf '%s\n' '서버와 센서 테스트 프로그램은 동시에 실행하지 마세요. 이 스크립트는 소스·DB를 수정하지 않습니다.'
