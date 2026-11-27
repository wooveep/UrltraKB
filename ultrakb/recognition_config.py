"""Independent OCR/vision settings and endpoint-paired in-memory credentials."""

import ipaddress
import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from dotenv import dotenv_values
from pydantic import Field, field_validator

from ultrakb.source_records import Digest, Record

from .recognition.models import RecognitionSettings


def endpoint_identity(endpoint):
    if not isinstance(endpoint, str) or not endpoint.strip():
        raise ValueError("A recognition endpoint must be a complete URL")
    parts = urlsplit(endpoint)
    host = parts.hostname or ""
    try:
        local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host == "localhost"
    if (
        parts.scheme not in {"http", "https"}
        or not host
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
        or parts.scheme == "http"
        and not local
    ):
        raise ValueError("Recognition endpoints require HTTPS (HTTP only for loopback tests)")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return f"{parts.scheme}://{host.lower()}:{port}{parts.path}"


class OcrConfig(Record):
    mode: str = "off"
    backend: str = "local_light"
    profile: str = "rapidocr-3.4.0-ppocrv4-cpu-v1"
    endpoint: str = "https://paddleocr.aistudio-app.com/api/v2/ocr/jobs"
    model: str = "PaddleOCR-VL-1.6"
    discovered_attachments: str = "deferred"
    limits: RecognitionSettings = Field(default_factory=RecognitionSettings)

    @field_validator("mode", "backend", "discovered_attachments")
    @classmethod
    def choice(cls, value, info):
        allowed = {
            "mode": {"off", "auto"},
            "backend": {"local_light", "cloud_full"},
            "discovered_attachments": {"deferred", "allowed"},
        }
        if value not in allowed[info.field_name]:
            raise ValueError("Unknown recognition choice")
        return value

    @field_validator("endpoint")
    @classmethod
    def endpoint_valid(cls, value):
        endpoint_identity(value)
        return value


class VisionConfig(Record):
    enabled: bool = False
    source: str = "dedicated"
    model: str = "deepseek/deepseek-flash"
    endpoint: str | None = None
    verified_connection: Digest | None = None
    max_calls: int = Field(default=16, ge=0, le=1000)
    max_output_tokens: int = Field(default=1024, ge=64, le=8192)

    @field_validator("source")
    @classmethod
    def source_valid(cls, value):
        if value not in {"dedicated", "reuse_main"}:
            raise ValueError("Unknown vision connection source")
        return value

    @field_validator("endpoint")
    @classmethod
    def endpoint_valid(cls, value):
        if value is not None:
            endpoint_identity(value)
        return value


@dataclass(frozen=True)
class PairedCredential:
    endpoint: str
    key: str | None = field(default=None, repr=False)
    source: str = "unconfigured"


def match_paired_credential(endpoint, layers, *, identify=endpoint_identity):
    """Resolve a key from independent, explicitly paired configuration layers."""
    target = identify(endpoint)
    for source, binding, key in layers:
        if not isinstance(key, str) or not key.strip() or not binding:
            continue
        try:
            match = target is not None and identify(binding) == target
        except ValueError:
            match = False
        if match:
            return PairedCredential(endpoint, key.strip(), source)
    return PairedCredential(endpoint)


def paired_credential(root, role, endpoint, *, environment=None):
    """Select the endpoint first; never combine a key with another layer's binding."""
    from ultrakb import config

    prefix = "ULTRAKB_" + role.upper()
    layers = []
    if root is not None:
        layers.append(("kb", dotenv_values(root / ".env")))
    layers.extend(
        [
            ("environment", dict(os.environ) if environment is None else environment),
            ("global", dotenv_values(config.GLOBAL_CONFIG_DIR / ".env")),
        ]
    )
    return match_paired_credential(
        endpoint,
        (
            (source, values.get(prefix + "_CREDENTIAL_ENDPOINT"), values.get(prefix + "_API_KEY"))
            for source, values in layers
        ),
    )


def vision_connection_identity(model, endpoint):
    from .recognition.policy import digest

    return digest(["vision-pixels-v1", model, endpoint_identity(endpoint) if endpoint else None])


def settings_from_values(values):
    ocr, vision = (
        OcrConfig.model_validate(values.get("ocr") or {}),
        VisionConfig.model_validate(values.get("vision") or {}),
    )
    settings = ocr.limits.model_copy(
        update={
            "ocr": ocr.mode,
            "route": ocr.backend,
            "vision": vision.enabled,
            "profile": ocr.profile,
            "max_vision_calls": vision.max_calls,
        }
    )
    return RecognitionSettings.model_validate_json(settings.model_dump_json())


def credential_updates(request, values):
    updates = {}
    for role, record in (("ocr", OcrConfig), ("vision", VisionConfig)):
        field_name = role + "_api_key"
        if field_name not in request.model_fields_set:
            continue
        secret = getattr(request, field_name)
        key = secret.get_secret_value() if secret is not None else None
        if key is not None and (not key or key != "".join(key.splitlines())):
            raise ValueError("Recognition keys must be nonempty and contain no line separators")
        selected = record.model_validate(values.get(role) or {})
        endpoint = selected.endpoint
        if key is not None and endpoint is None:
            raise ValueError("Saving a recognition key requires its selected endpoint")
        if key is not None:
            endpoint_identity(endpoint)
        prefix = "ULTRAKB_" + role.upper()
        updates[prefix + "_API_KEY"] = key
        updates[prefix + "_CREDENTIAL_ENDPOINT"] = endpoint if key is not None else None
    return updates


def public_settings(root, values):
    ocr, vision = (
        OcrConfig.model_validate(values.get("ocr") or {}),
        VisionConfig.model_validate(values.get("vision") or {}),
    )
    return {
        "ocr": ocr,
        "vision": vision,
        "ocr_has_key": bool(paired_credential(root, "ocr", ocr.endpoint).key)
        if ocr.backend == "cloud_full"
        else False,
        "vision_has_key": bool(paired_credential(root, "vision", vision.endpoint).key)
        if vision.source == "dedicated" and vision.endpoint
        else False,
    }


def capture_connections(root, values, main_bundle):
    """A private in-memory projection captured with the same settings-file versions."""
    from dataclasses import asdict

    from ultrakb.config import LlmCredentialBundle
    from ultrakb.llm_bindings import connection_configured

    ocr = OcrConfig.model_validate(values.get("ocr") or {})
    vision = VisionConfig.model_validate(values.get("vision") or {})
    result = {"ocr": None, "vision": None, "vision_model": None, "vision_verified": False}
    if ocr.backend == "cloud_full":
        result["ocr"] = asdict(paired_credential(root, "ocr", ocr.endpoint))
    if vision.source == "reuse_main":
        bundle, model = main_bundle, values["model"]
    else:
        pair = paired_credential(root, "vision", vision.endpoint) if vision.endpoint else None
        bundle = LlmCredentialBundle(
            api_key=pair.key if pair else None,
            base_url=vision.endpoint,
            timeout=30.0,
        )
        model = vision.model
    result.update(
        vision=asdict(bundle),
        vision_model=model,
        vision_verified=bool(
            vision.enabled
            and connection_configured(model, bundle)
            and vision.verified_connection == vision_connection_identity(model, bundle.base_url)
        ),
    )
    return result
