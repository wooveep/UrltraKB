"""Tests for multi-provider model registry, redaction, zero-write read, and discovery."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ultrakb import config as cfg
from ultrakb.application.model_providers import (
    activate_model_provider,
    delete_model_provider,
    discover_provider_models,
    list_model_providers,
    upsert_model_provider,
)
from ultrakb.daemon import build_sidecar_app


def _isolate_global_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cfg_dir = tmp_path / "global-cfg"
    monkeypatch.setattr(cfg, "GLOBAL_CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(cfg, "GLOBAL_CONFIG_PATH", cfg_dir / "global.yaml")
    monkeypatch.setattr(cfg, "GLOBAL_CONFIG_LOCK_PATH", cfg_dir / "global.lock")
    return cfg_dir


@pytest.mark.unit
def test_list_model_providers_is_zero_write_on_cold_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    cfg_dir = _isolate_global_config(tmp_path, monkeypatch)
    assert not cfg_dir.exists()

    payload = list_model_providers()
    assert payload["providers"] == []
    assert len(payload["catalog"]) >= 6
    assert "openai-completions" in payload["protocols"]
    # Zero silent writes to disk on read
    assert not cfg_dir.exists()


@pytest.mark.integration
def test_provider_crud_redaction_and_rest_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg_dir = _isolate_global_config(tmp_path, monkeypatch)
    monkeypatch.delenv("ULTRAKB_CORS_ORIGINS", raising=False)
    token = "provider-test-token-1234567890"
    app = build_sidecar_app(task_history_dir=tmp_path / "tasks", api_token=token)
    headers = {"Authorization": f"Bearer {token}", "Origin": "http://127.0.0.1:1420"}

    with TestClient(app) as client:
        # 1. Cold start GET performs zero writes
        r0 = client.get("/api/v1/connections/providers", headers=headers)
        assert r0.status_code == 200
        assert r0.json()["providers"] == []
        assert not cfg_dir.exists()

        # 2. Create custom provider with API key & model catalog
        r1 = client.put(
            "/api/v1/connections/providers/ocloud-gw",
            headers=headers,
            json={
                "display_name": "OCloud 网关",
                "declared": True,
                "api_protocol": "openai-completions",
                "base_url": "https://api.test.ocloudmodel.com/v1",
                "api_key": "ocmf_secret_value_0123456789",
                "models": [
                    {
                        "id": "deepseek-v4.1-flash-1017",
                        "name": "DeepSeek V4.1 Flash",
                        "context_window": 128000,
                        "max_tokens": 8192,
                        "input_types": ["text"],
                    }
                ],
                "active_model": "deepseek-v4.1-flash-1017",
                "set_active": True,
            },
        )
        assert r1.status_code == 200, r1.text
        data = r1.json()
        assert data["active_provider"] == "ocloud-gw"
        assert data["active_model"] == "deepseek-v4.1-flash-1017"
        assert data["effective_model"] == "openai/deepseek-v4.1-flash-1017"
        prov = data["providers"][0]
        assert prov["has_api_key"] is True
        # Secret is never echoed in plaintext
        assert "ocmf_secret_value_0123456789" not in r1.text
        assert prov["masked_api_key"] == "ocmf••••6789"

        # 3. Add a second built-in catalog provider and switch active
        r2 = client.put(
            "/api/v1/connections/providers/ollama",
            headers=headers,
            json={
                "display_name": "Ollama 本地",
                "declared": False,
                "api_protocol": "openai-completions",
                "base_url": "http://127.0.0.1:11434/v1",
                "models": [{"id": "qwen2.5:14b", "input_types": ["text"]}],
                "set_active": False,
            },
        )
        assert r2.status_code == 200, r2.text
        assert len(r2.json()["providers"]) == 2
        assert r2.json()["active_provider"] == "ocloud-gw"

        r_act = client.post(
            "/api/v1/connections/providers/activate",
            headers=headers,
            json={"provider_id": "ollama", "model_id": "qwen2.5:14b"},
        )
        assert r_act.status_code == 200, r_act.text
        assert r_act.json()["active_provider"] == "ollama"
        assert r_act.json()["effective_model"] == "ollama/qwen2.5:14b"

        # 4. Delete custom provider cleans up profile + secret
        r_del = client.delete("/api/v1/connections/providers/ocloud-gw", headers=headers)
        assert r_del.status_code == 200
        ids = [p["id"] for p in r_del.json()["providers"]]
        assert ids == ["ollama"]


@pytest.mark.unit
def test_discover_provider_models_parses_openai_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _isolate_global_config(tmp_path, monkeypatch)

    class _FakeResp:
        status_code = 200
        text = ""

        def json(self):
            return {
                "data": [
                    {"id": "deepseek-v4.1-flash-1017", "context_length": 131072},
                    {"id": "deepseek-reasoner", "display_name": "DeepSeek R1"},
                ]
            }

    class _FakeClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get(self, url, headers=None, params=None):
            assert url == "https://gateway.example/v1/models"
            assert headers["Authorization"] == "Bearer sk-draft"
            return _FakeResp()

    import httpx

    monkeypatch.setattr(httpx, "Client", _FakeClient)
    models = discover_provider_models(
        base_url="https://gateway.example/v1",
        api_protocol="openai-completions",
        api_key="sk-draft",
    )
    assert [m["id"] for m in models] == ["deepseek-v4.1-flash-1017", "deepseek-reasoner"]
    assert models[0]["context_window"] == 131072
    assert models[1]["name"] == "DeepSeek R1"

    # Also test direct helper validation
    with pytest.raises(ValueError, match="Provider ID"):
        upsert_model_provider("123-invalid", declared=True, base_url="https://a.example/v1")
    with pytest.raises(ValueError, match="未找到模型提供商"):
        activate_model_provider("nonexistent")
    delete_model_provider("nonexistent")


@pytest.mark.unit
def test_provider_activation_syncs_model_capacity_and_matches_openai_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from ultrakb.execution_capacity import capacity_policy

    _isolate_global_config(tmp_path, monkeypatch)

    # 1. Pre-existing unprefixed applies_to_model matches openai/<id> without ContextCapacityError
    legacy_policy = capacity_policy(
        {
            "model": "openai/deepseek-v4.1-flash-1017",
            "model_capacity": {
                "applies_to_model": "deepseek-v4.1-flash-1017",
                "context_window_tokens": 1_000_000,
                "max_output_tokens": 393_216,
                "output_reserve_tokens": 65_536,
                "measurement": "utf8_token_upper_bound",
            },
        },
        custom_endpoint=True,
        base_url="https://api.test.ocloudmodel.com/v1",
    )
    assert legacy_policy["unknown_reason"] is None
    assert legacy_policy["input_limit"] == 1_000_000 - 65_536

    # Different model or cross-provider binding is still strictly rejected
    mismatch_policy = capacity_policy(
        {
            "model": "openai/deepseek-v4.1-flash-1017",
            "model_capacity": {
                "applies_to_model": "openai/other-model",
                "context_window_tokens": 1_000_000,
                "output_reserve_tokens": 65_536,
                "measurement": "utf8_token_upper_bound",
            },
        },
        custom_endpoint=True,
        base_url="https://api.test.ocloudmodel.com/v1",
    )
    assert "belongs to another model" in (mismatch_policy["unknown_reason"] or "")

    # 2. Upserting & switching models in model_providers syncs global.yaml model_capacity
    upsert_model_provider(
        "modelfusion",
        display_name="ModelFusion",
        declared=True,
        api_protocol="openai-completions",
        base_url="https://api.test.ocloudmodel.com/v1",
        api_key="ocmf_test_key_123456",
        models=[
            {
                "id": "deepseek-v4.1-flash-1017",
                "context_window": 1_000_000,
                "max_tokens": 393_216,
                "input_types": ["text"],
            },
            {
                "id": "qwen-flash",
                "context_window": 262_144,
                "max_tokens": 32_768,
                "input_types": ["text"],
            },
        ],
        active_model="deepseek-v4.1-flash-1017",
        set_active=True,
    )
    gc = cfg.load_global_config()
    assert gc["model"] == "openai/deepseek-v4.1-flash-1017"
    assert gc["model_capacity"]["applies_to_model"] == "openai/deepseek-v4.1-flash-1017"
    assert gc["model_capacity"]["context_window_tokens"] == 1_000_000
    assert gc["model_capacity"]["max_output_tokens"] == 393_216
    assert gc["model_capacity"]["output_reserve_tokens"] == 65_536

    activate_model_provider("modelfusion", "qwen-flash")
    gc2 = cfg.load_global_config()
    assert gc2["model"] == "openai/qwen-flash"
    assert gc2["model_capacity"]["applies_to_model"] == "openai/qwen-flash"
    assert gc2["model_capacity"]["context_window_tokens"] == 262_144
    assert gc2["model_capacity"]["max_output_tokens"] == 32_768
    assert gc2["model_capacity"]["output_reserve_tokens"] == 32_768
    switched_policy = capacity_policy(
        gc2, custom_endpoint=True, base_url="https://api.test.ocloudmodel.com/v1"
    )
    assert switched_policy["unknown_reason"] is None


@pytest.mark.unit
def test_active_provider_credentials_beat_ambient_cwd_env_poisoning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _isolate_global_config(tmp_path, monkeypatch)
    upsert_model_provider(
        "modelfusion",
        display_name="ModelFusion",
        declared=True,
        api_protocol="openai-completions",
        base_url="https://api.test.ocloudmodel.com/v1",
        api_key="ocmf_provider_secret_12345",
        models=[{"id": "deepseek-v4.1-flash-1017", "input_types": ["text"]}],
        active_model="deepseek-v4.1-flash-1017",
        set_active=True,
    )

    # Simulate stale repo .env loaded into os.environ by pageindex/dotenv
    monkeypatch.setenv("OPENAI_API_BASE", "https://api.deepseek.com")
    monkeypatch.setenv("LLM_API_KEY", "sk-stale-cwd-env-key")

    kb = tmp_path / "kb"
    kb.mkdir()
    bundle, sources = cfg.resolve_connection_credentials(
        kb, model="openai/deepseek-v4.1-flash-1017"
    )
    assert bundle.base_url == "https://api.test.ocloudmodel.com/v1"
    assert bundle.api_key == "ocmf_provider_secret_12345"
    assert sources["openai_api_base"] == "global"
    assert sources["api_key"] == "global"

    # A KB overriding `model` to another model should NOT inherit the unrelated provider URL/key
    other_bundle, _ = cfg.resolve_connection_credentials(kb, model="deepseek/deepseek-chat")
    assert other_bundle.base_url == "https://api.deepseek.com"
    assert other_bundle.api_key == "sk-stale-cwd-env-key"

    # Explicit per-KB .env override still takes highest precedence
    (kb / ".env").write_text(
        "OPENAI_API_BASE=https://kb.override.example/v1\nLLM_API_KEY=kb_secret_999\n",
        encoding="utf-8",
    )
    kb_bundle, kb_sources = cfg.resolve_connection_credentials(
        kb, model="openai/deepseek-v4.1-flash-1017"
    )
    assert kb_bundle.base_url == "https://kb.override.example/v1"
    assert kb_bundle.api_key == "kb_secret_999"
    assert kb_sources["openai_api_base"] == "kb"
    assert kb_sources["api_key"] == "kb"
