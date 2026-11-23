import stat

import pytest

from scripts.add_frontend_cors import BASE_ORIGINS, ORIGINS, update


def test_append_keeps_other_settings_and_private_backup(tmp_path):
    path = tmp_path / ".env"
    original = '# board\nHANDSON_AGENT_URL=http://127.0.0.1:8767\nTOKEN=test-only\nHANDSON_CORS_ORIGINS="http://localhost:8081,http://192.168.1.19:8081" # local\n'
    path.write_text(original)
    path.chmod(0o640)
    backup = update(path)
    assert backup.read_text() == original
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    changed = path.read_text()
    assert changed.startswith("# board\nHANDSON_AGENT_URL=http://127.0.0.1:8767\nTOKEN=test-only\n")
    assert "http://192.168.1.19:8081" in changed
    assert all(origin in changed for origin in ORIGINS)
    assert update(path) is None
    assert path.read_text() == changed


def test_missing_cors_adds_default_origins_without_overwriting(tmp_path):
    path = tmp_path / ".env"
    path.write_text("HANDSON_MODE=hardware")
    update(path)
    assert path.read_text().startswith("HANDSON_MODE=hardware\n")
    assert all(origin in path.read_text() for origin in (*BASE_ORIGINS, *ORIGINS))


@pytest.mark.parametrize(
    "value",
    [
        "HANDSON_CORS_ORIGINS=http://a\nHANDSON_CORS_ORIGINS=http://b\n",
        "HANDSON_CORS_ORIGINS=${CUSTOM_ORIGINS}\n",
        "HANDSON_CORS_ORIGINS=http://a http://b\n",
    ],
)
def test_ambiguous_settings_are_not_modified(tmp_path, value):
    path = tmp_path / ".env"
    path.write_text(value)
    with pytest.raises(ValueError):
        update(path)
    assert path.read_text() == value
    assert not list(tmp_path.glob(".env.cors-backup-*"))


def test_refuses_symlinks(tmp_path):
    target = tmp_path / "target"
    target.write_text("TOKEN=test-only\n")
    path = tmp_path / ".env"
    path.symlink_to(target)
    with pytest.raises(ValueError):
        update(path)
    assert target.read_text() == "TOKEN=test-only\n"
