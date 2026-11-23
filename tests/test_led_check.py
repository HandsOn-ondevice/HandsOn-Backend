import io
from urllib.error import HTTPError
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from scripts import check_hardware_led
from tests.conftest import OP, Flow
from tests.test_hardware_provenance import FakeHardware


@pytest.mark.parametrize(
    "observations, verified",
    [(["준비확인", "켜짐", "꺼짐"], True), (["준비확인", "안켜짐"], False)],
)
def test_led_checker_observations_and_cleanup(settings, monkeypatch, observations, verified):
    from dataclasses import replace

    with TestClient(
        create_app(replace(settings, mode="hardware"), device=FakeHardware())
    ) as client:

        def local_http(request, timeout):
            url = urlsplit(request.full_url)
            response = client.request(
                request.method,
                url.path + ("?" + url.query if url.query else ""),
                content=request.data,
                headers=dict(request.header_items()),
            )
            if response.status_code >= 400:
                raise HTTPError(
                    request.full_url,
                    response.status_code,
                    "error",
                    {},
                    io.BytesIO(response.content),
                )
            return io.BytesIO(response.content)

        monkeypatch.setattr(check_hardware_led, "urlopen", local_http)
        inputs = iter(observations)
        monkeypatch.setattr("builtins.input", lambda _: next(inputs))
        checker = check_hardware_led.LedCheck("http://testserver")
        try:
            if verified:
                checker.run()
            else:
                with pytest.raises(RuntimeError, match="점등"):
                    checker.run()
        finally:
            assert checker.cleanup()
        session = checker.get()
        assert session["phase"] == "cancelled"
        assert session["actuator"]["state"] == "off"
        # 기존 세션은 새로 만들거나 취소하지 않습니다.
        existing = Flow(client)
        count = len(client.get("/api/v1/sessions", headers=OP).json())
        another = check_hardware_led.LedCheck("http://testserver")
        with pytest.raises(RuntimeError, match="기존 진행"):
            another.run()
        assert another.cleanup()
        assert existing.get()["phase"] == "preparing"
        assert len(client.get("/api/v1/sessions", headers=OP).json()) == count
