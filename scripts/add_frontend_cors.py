"""Append frontend development origins to the board .env without exposing other values."""

import argparse
import os
import re
import shlex
import stat
from datetime import UTC, datetime
from pathlib import Path

ORIGINS = (
    "http://localhost:8094",
    "http://127.0.0.1:8094",
    "http://localhost:9325",
    "http://127.0.0.1:9325",
)
BASE_ORIGINS = ("http://localhost:8081", "http://localhost:19006")
KEY = "HANDSON_CORS_ORIGINS"
PATTERN = re.compile(r"^\s*(?:export\s+)?HANDSON_CORS_ORIGINS\s*=")


def update(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("기존 .env 일반 파일을 지정하세요. 새 환경 파일은 만들지 않습니다.")
    original = path.read_text(encoding="utf-8")
    lines = original.splitlines(keepends=True)
    matches = [i for i, line in enumerate(lines) if PATTERN.match(line)]
    if len(matches) > 1:
        raise ValueError("CORS 설정이 중복되어 있습니다. 한 줄로 정리한 뒤 실행하세요.")
    if matches:
        value = lines[matches[0]].split("=", 1)[1].strip()
        parts = shlex.split(value, comments=True)
        if len(parts) > 1 or "$" in value or "`" in value:
            raise ValueError("CORS 설정은 쉼표로 구분한 실제 주소여야 합니다.")
        existing = [v.strip() for v in (parts[0] if parts else "").split(",") if v.strip()]
    else:
        existing = list(BASE_ORIGINS)
    combined = list(dict.fromkeys([*existing, *ORIGINS]))
    if matches and combined == existing:
        return None
    line = f"{KEY}={','.join(combined)}\n"
    if matches:
        lines[matches[0]] = line
    else:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines.append(line)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
    backup = path.with_name(f"{path.name}.cors-backup-{stamp}")
    with backup.open("x", encoding="utf-8") as output:
        os.chmod(backup, 0o600)
        output.write(original)
    # Write in place to preserve ownership and permissions used by the user service.
    with path.open("w", encoding="utf-8") as output:
        output.write("".join(lines))
    return backup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    args = parser.parse_args()
    mode = stat.S_IMODE(args.env_file.stat().st_mode)
    backup = update(args.env_file)
    assert stat.S_IMODE(args.env_file.stat().st_mode) == mode
    print("CORS 주소 추가 완료" if backup else "필요한 CORS 주소가 이미 있습니다.")
    if backup:
        print(f"백업: {backup}")
    print("기존 서비스에 적용: systemctl --user restart handson-backend.service")


if __name__ == "__main__":
    main()
