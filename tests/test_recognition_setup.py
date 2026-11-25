"""Tests for local CPU RapidOCR packaging, Baidu PaddleOCR probing, and Vision verification."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from ultrakb.api import create_app
from ultrakb.application import recognition_setup
from ultrakb.parsing.contracts import ParserConfig
from ultrakb.parsing.local_engines import RapidOcrLocalParser
from ultrakb.recognition.local import LocalOcrUnavailable


def test_get_local_ocr_status_reports_none_python_and_offline_sources(monkeypatch, tmp_path):
    monkeypatch.setattr(recognition_setup, "profile_root", lambda: tmp_path / "rapidocr-profile")
    monkeypatch.setattr(
        recognition_setup,
        "installed_profile",
        lambda root=None: (_ for _ in ()).throw(LocalOcrUnavailable("not installed")),
    )
    monkeypatch.setattr(recognition_setup, "is_rapidocr_installed", lambda: False)

    status_none = recognition_setup.get_local_ocr_status()
    assert status_none["available"] is False
    assert status_none["active_source"] == "none"
    assert status_none["locked_profile"]["installed"] is False

    monkeypatch.setattr(recognition_setup, "is_rapidocr_installed", lambda: True)
    status_py = recognition_setup.get_local_ocr_status()
    assert status_py["available"] is True
    assert status_py["active_source"] == "python_env"

    monkeypatch.setattr(
        recognition_setup,
        "installed_profile",
        lambda root=None: (
            tmp_path / "rapidocr-profile",
            {"engine_version": "3.4.0", "runtime_version": "1.23.2"},
        ),
    )
    status_pkg = recognition_setup.get_local_ocr_status()
    assert status_pkg["available"] is True
    assert status_pkg["active_source"] == "offline_package"
    assert status_pkg["locked_profile"]["installed"] is True


def test_import_local_ocr_package_validates_zip_and_delegates(monkeypatch, tmp_path):
    with pytest.raises(ValueError, match="不存在"):
        recognition_setup.import_local_ocr_package(str(tmp_path / "missing.zip"))

    bad_ext = tmp_path / "package.tar"
    bad_ext.write_bytes(b"not-a-zip")
    with pytest.raises(ValueError, match=r"\.zip"):
        recognition_setup.import_local_ocr_package(str(bad_ext))

    good_zip = tmp_path / "rapidocr.zip"
    good_zip.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    imported_paths: list[Path] = []

    monkeypatch.setattr(
        "ultrakb.recognition.cpu_package.import_cpu_package",
        lambda path, *, check_stop=None: (
            imported_paths.append(Path(path)) or (tmp_path / "installed", {})
        ),
    )
    monkeypatch.setattr(
        recognition_setup,
        "get_local_ocr_status",
        lambda: {"available": True, "active_source": "offline_package"},
    )

    result = recognition_setup.import_local_ocr_package(str(good_zip))
    assert imported_paths == [good_zip]
    assert result["active_source"] == "offline_package"


def test_rapidocr_local_parser_detects_locked_offline_profile(monkeypatch, tmp_path):
    parser = RapidOcrLocalParser()
    monkeypatch.setattr(RapidOcrLocalParser, "_find_engine_module", staticmethod(lambda: None))
    monkeypatch.setattr(
        "ultrakb.recognition.local.installed_profile",
        lambda root=None: (tmp_path / "profile", {"profile_id": "test"}),
    )
    ok, reason = parser.is_available(ParserConfig(provider_id="rapidocr_local"))
    assert ok is True
    assert reason is None


def test_paddle_ocr_connection_probe_auth_and_secret_redaction(monkeypatch):
    def _make_client(status_code: int):
        class _FakeClient:
            def __init__(self, **_kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def get(self, url, headers=None):
                assert url.endswith("/probe-connection-check")
                assert headers["Authorization"] == "Bearer secret-paddle-token-xyz"
                return httpx.Response(status_code, request=httpx.Request("GET", url))

        return _FakeClient

    monkeypatch.setattr(recognition_setup.httpx, "Client", _make_client(404))
    ok_res = recognition_setup.test_paddle_ocr_connection(
        endpoint="https://paddleocr.aistudio-app.com/api/v2/ocr/jobs",
        api_key="secret-paddle-token-xyz",
        model="PaddleOCR-VL-1.6",
    )
    assert ok_res["ok"] is True
    assert ok_res["status_code"] == 404
    assert "secret-paddle-token-xyz" not in str(ok_res)

    monkeypatch.setattr(recognition_setup.httpx, "Client", _make_client(401))
    bad_res = recognition_setup.test_paddle_ocr_connection(
        endpoint="https://paddleocr.aistudio-app.com/api/v2/ocr/jobs",
        api_key="secret-paddle-token-xyz",
        model="PP-StructureV3",
    )
    assert bad_res["ok"] is False
    assert bad_res["status_code"] == 401
    assert "secret-paddle-token-xyz" not in str(bad_res)

    with pytest.raises(ValueError, match="HTTPS"):
        recognition_setup.test_paddle_ocr_connection(
            endpoint="http://paddleocr.example.com/api/v2/ocr/jobs",
            api_key="secret-paddle-token-xyz",
        )


def test_parse_vision_json_tolerates_markdown_fences_and_think_tags():
    from ultrakb.application.recognition_connections import _parse_vision_json

    assert _parse_vision_json('{"left":"red","right":"blue"}') == {
        "left": "red",
        "right": "blue",
    }
    assert _parse_vision_json('```json\n{\n  "left": "red",\n  "right": "blue"\n}\n```') == {
        "left": "red",
        "right": "blue",
    }
    assert _parse_vision_json(
        '<think>checking image</think>\nResult: {"left": "Red", "right": "Blue"}'
    ) == {"left": "Red", "right": "Blue"}
    with pytest.raises(ValueError, match="无法解析为颜色 JSON"):
        _parse_vision_json("")


def test_vision_verification_handles_pass_and_failure(monkeypatch):
    monkeypatch.setattr(
        recognition_setup,
        "_effective_values",
        lambda kb_dir=None: {"model": "openai/gpt-4.1-mini", "vision": {}},
    )
    with patch(
        "ultrakb.application.recognition_connections.verify_vision_connection",
        return_value="sha256:" + "a" * 64,
    ):
        passed = recognition_setup.test_and_verify_vision_connection(source="reuse_main")
    assert passed["verified"] is True
    assert passed["verified_connection"] == "sha256:" + "a" * 64

    with patch(
        "ultrakb.application.recognition_connections.verify_vision_connection",
        side_effect=ValueError("The response did not verify actual image capability"),
    ):
        failed = recognition_setup.test_and_verify_vision_connection(source="reuse_main")
    assert failed["verified"] is False
    assert failed["verified_connection"] is None
    assert "实测未通过" in failed["message"]


def test_recognition_setup_api_endpoints(monkeypatch, tmp_path):
    monkeypatch.setenv("ULTRAKB_API_TOKEN", "test-secret-token")
    app = create_app()
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-secret-token"}

    monkeypatch.setattr(
        recognition_setup,
        "get_local_ocr_status",
        lambda: {
            "available": False,
            "active_source": "none",
            "locked_profile": {
                "installed": False,
                "profile_id": "rapidocr-3.4.0-ppocrv4-cpu-v1",
                "path": str(tmp_path),
                "engine_version": "3.4.0",
                "runtime_version": "1.23.2",
                "reason": "not installed",
            },
            "python_package": {"installed": False, "module": None},
            "can_install_online": False,
            "online_install_reason": "need uv",
            "install_hint": "import zip",
        },
    )
    resp = client.get("/api/v1/recognition/local-ocr/status", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["active_source"] == "none"

    monkeypatch.setattr(
        recognition_setup,
        "test_paddle_ocr_connection",
        lambda **_kwargs: {
            "ok": True,
            "endpoint": recognition_setup.PADDLE_OCR_DEFAULT_ENDPOINT,
            "model": "PaddleOCR-VL-1.6",
            "status_code": 404,
            "latency_ms": 42.0,
            "message": "ok",
        },
    )
    ocr_resp = client.post(
        "/api/v1/recognition/ocr/test",
        json={"model": "PaddleOCR-VL-1.6", "api_key": "tok-123"},
        headers=headers,
    )
    assert ocr_resp.status_code == 200
    assert ocr_resp.json()["ok"] is True

    monkeypatch.setattr(
        recognition_setup,
        "test_and_verify_vision_connection",
        lambda **_kwargs: {
            "verified": True,
            "verified_connection": "sha256:" + "b" * 64,
            "source": "reuse_main",
            "model": "openai/gpt-4.1-mini",
            "message": "ok",
        },
    )
    vision_resp = client.post(
        "/api/v1/recognition/vision/test",
        json={"source": "reuse_main"},
        headers=headers,
    )
    assert vision_resp.status_code == 200
    assert vision_resp.json()["verified"] is True
