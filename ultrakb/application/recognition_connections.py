"""Explicit synthetic image capability verification; never part of settings reads."""

import base64
import io
import json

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
                                "Return JSON with left and right containing "
                                "the visible colors in English."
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
            generation_options={"max_tokens": 64},
        ),
    )
    value = json.loads(response.text)
    if (
        response.finish_reason != "stop"
        or value.get("left", "").lower() != "red"
        or value.get("right", "").lower() != "blue"
    ):
        raise ValueError("The response did not verify actual image capability")
    return vision_connection_identity(model, bundle.base_url)
