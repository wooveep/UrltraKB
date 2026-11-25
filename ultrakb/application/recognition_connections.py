"""Explicit synthetic image capability verification; never part of settings reads."""

import base64
import io
import json
import re
from typing import Any

from PIL import Image, ImageDraw

from ultrakb.config import (
    DEFAULT_CONFIG,
    LlmCredentialBundle,
    load_global_config,
    resolve_credential_bundle,
    resolve_effective_config,
)
from ultrakb.llm_execution import CompletionExecutor, ModelCallPolicy, ModelRequest, RoleBindings
from ultrakb.recognition_config import endpoint_identity, vision_connection_identity


def _parse_vision_json(text: str) -> dict[str, Any]:
    """Parse JSON from a vision model response, tolerating markdown fences or <think> tags."""
    cleaned = (text or "").strip()
    cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.DOTALL | re.IGNORECASE).strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    snippet = cleaned[:120].replace("\n", " ")
    raise ValueError(f"模型返回内容无法解析为颜色 JSON（收到：{snippet or '空响应'}）")


def verify_vision_connection(
    model, endpoint, key, *, reuse_main=False, root=None, cancelled=lambda: False
):
    if reuse_main:
        effective = (
            {**DEFAULT_CONFIG, **load_global_config()}
            if root is None
            else resolve_effective_config(root)[0]
        )
        model = effective["model"]
        if root is None:
            from ultrakb.config import resolve_connection_credentials

            credentials, _ = resolve_connection_credentials(None, model=model)
            bundle = credentials
        else:
            bundle = resolve_credential_bundle(root)
    else:
        if not key or not endpoint:
            raise ValueError("An independent vision endpoint and paired key are required")
        endpoint_identity(endpoint)
        bundle = LlmCredentialBundle(api_key=key, base_url=endpoint, timeout=20)
    image = Image.new("RGB", (96, 48), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 47, 47), fill="red")
    draw.rectangle((48, 0, 95, 47), fill="blue")
    output = io.BytesIO()
    image.save(output, "PNG")
    import time

    executor = CompletionExecutor(
        RoleBindings(
            None,
            LlmCredentialBundle(),
            vision_model=model,
            vision_bundle=bundle,
            vision_verified=True,
        ),
        ModelCallPolicy(
            max_calls=1, retries=0, deadline=time.monotonic() + 25, cancelled=cancelled
        ),
    )
    response = executor.complete(
        "vision",
        ModelRequest(
            [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                "Return ONLY a raw JSON object (no markdown fences) with keys "
                                '"left" and "right" containing the visible colors in English.'
                            ),
                        },
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": "data:image/png;base64,"
                                + base64.b64encode(output.getvalue()).decode()
                            },
                        },
                    ],
                }
            ],
            operation="vision_connection_test",
            stage="capability",
            generation_options={"max_tokens": 2048},
        ),
    )
    if response.finish_reason == "length" and not (response.text or "").strip():
        raise ValueError("模型思考或输出超过长度上限（finish_reason=length），未生成最终 JSON")
    value = _parse_vision_json(response.text)
    left = str(value.get("left", "")).strip().lower()
    right = str(value.get("right", "")).strip().lower()
    if response.finish_reason != "stop" or left != "red" or right != "blue":
        raise ValueError(
            f"模型未正确识别红蓝测试图（finish_reason={response.finish_reason}, "
            f"left={left!r}, right={right!r}）"
        )
    return vision_connection_identity(model, bundle.base_url)
