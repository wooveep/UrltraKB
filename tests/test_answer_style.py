"""Tests for natural answer styles, lean Q&A schema, and answer generation params."""

from __future__ import annotations

import pytest

from ultrakb.agent.answer_style import (
    QUERY_SCHEMA_MD,
    format_answer_style_instructions,
    merge_answer_role_generation,
    normalize_answer_style,
    supports_explicit_temperature,
)
from ultrakb.agent.query import build_query_agent
from ultrakb.config_validation import validate_runtime_config
from ultrakb.source_context import ANSWER_SOURCE_RULES


@pytest.mark.unit
def test_answer_style_prompts_and_lean_schema(tmp_path):
    assert len(ANSWER_SOURCE_RULES) <= 1500
    assert "not_attempted" not in ANSWER_SOURCE_RULES
    assert "OKF" not in QUERY_SCHEMA_MD

    agent_natural = build_query_agent(
        str(tmp_path), "openai/gpt-4o-mini", language="zh-CN", answer_style="natural"
    )
    assert "Response Style (Natural Advisor)" in (agent_natural.instructions or "")
    assert "技术顾问口吻" in (agent_natural.instructions or "")
    assert "OKF" not in (agent_natural.instructions or "")

    agent_concise = build_query_agent(
        str(tmp_path), "openai/gpt-4o-mini", language="zh-CN", answer_style="concise"
    )
    assert "Response Style (Concise Direct)" in (agent_concise.instructions or "")

    agent_audit = build_query_agent(
        str(tmp_path), "openai/gpt-4o-mini", language="en", answer_style="audit"
    )
    assert "Response Style (Strict Audit)" in (agent_audit.instructions or "")
    assert "技术顾问口吻" not in (agent_audit.instructions or "")

    assert normalize_answer_style("unknown") == "natural"
    assert "Natural Advisor" in format_answer_style_instructions(None, language="en")


@pytest.mark.unit
def test_merge_answer_role_generation_and_reasoning_model_safety():
    # Default config with unset answer params must NOT invent role_generation entries.
    assert merge_answer_role_generation({"model": "openai/gpt-4o-mini"}) is None

    # Non-reasoning model receives both temperature and reasoning_effort when explicitly set.
    merged = merge_answer_role_generation(
        {
            "model": "openai/deepseek-v4.1-flash-1017",
            "answer_temperature": 0.35,
            "answer_reasoning_effort": "low",
        }
    )
    assert merged == {"answer": {"temperature": 0.35, "reasoning_effort": "low"}}

    # Reasoning-only models skip explicit temperature safely while keeping reasoning_effort.
    assert supports_explicit_temperature("openai/o3") is False
    assert supports_explicit_temperature("deepseek/deepseek-reasoner") is False
    assert supports_explicit_temperature("gpt-5.4") is False
    assert supports_explicit_temperature("openai/deepseek-v4.1-flash-1017") is True

    merged_reasoning = merge_answer_role_generation(
        {
            "model": "openai/o3",
            "answer_temperature": 0.35,
            "answer_reasoning_effort": "medium",
        }
    )
    assert merged_reasoning == {"answer": {"reasoning_effort": "medium"}}

    # Explicit role_generation["answer"] takes precedence.
    merged_override = merge_answer_role_generation(
        {
            "model": "openai/gpt-4o-mini",
            "answer_temperature": 0.35,
            "role_generation": {"answer": {"temperature": 0.1}},
        }
    )
    assert merged_override == {"answer": {"temperature": 0.1}}


@pytest.mark.unit
def test_runtime_config_validation_for_answer_options():
    validate_runtime_config(
        {
            "model": "openai/gpt-4o-mini",
            "language": "zh-CN",
            "answer_style": "concise",
            "answer_temperature": 0.35,
            "answer_reasoning_effort": "low",
        }
    )

    with pytest.raises(ValueError, match="answer_style"):
        validate_runtime_config(
            {"model": "openai/gpt-4o-mini", "language": "zh-CN", "answer_style": "chatty"}
        )

    with pytest.raises(ValueError, match="answer_temperature"):
        validate_runtime_config(
            {"model": "openai/gpt-4o-mini", "language": "zh-CN", "answer_temperature": 2.5}
        )

    with pytest.raises(ValueError, match="answer_reasoning_effort"):
        validate_runtime_config(
            {
                "model": "openai/gpt-4o-mini",
                "language": "zh-CN",
                "answer_reasoning_effort": "extreme",
            }
        )


def test_global_config_api_roundtrip_for_answer_style_and_params(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import ultrakb.api as api
    import ultrakb.config as cfg

    cfg_dir = tmp_path / "global-cfg"
    cfg_dir.mkdir(parents=True)
    monkeypatch.setattr(cfg, "GLOBAL_CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(cfg, "GLOBAL_CONFIG_PATH", cfg_dir / "global.yaml")
    monkeypatch.delenv("ULTRAKB_API_TOKEN", raising=False)

    with TestClient(api.create_app()) as client:
        r0 = client.get("/api/v1/config")
        assert r0.status_code == 200
        assert r0.json()["answer_style"] == "natural"
        assert r0.json()["answer_temperature"] is None
        assert r0.json()["answer_reasoning_effort"] is None

        r1 = client.patch(
            "/api/v1/config",
            json={
                "config": {
                    "answer_style": "concise",
                    "answer_temperature": 0.35,
                    "answer_reasoning_effort": "low",
                }
            },
        )
        assert r1.status_code == 200, r1.text
        data = r1.json()
        assert data["answer_style"] == "concise"
        assert data["answer_temperature"] == 0.35
        assert data["answer_reasoning_effort"] == "low"

        r_bad = client.patch("/api/v1/config", json={"config": {"answer_style": "invalid"}})
        assert r_bad.status_code == 400
