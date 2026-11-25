"""Captured per-role connections. Public main-role identities exclude independent vision."""

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Mapping

import litellm

from ultrakb.config import LlmCredentialBundle

ROLES = frozenset(
    {
        "compile",
        "document_index",
        "conversation_index",
        "conversation_retrieval",
        "knowledge_retrieval",
        "answer",
        "vision",
    }
)
# These SDKs use device login, workload credentials, or an unauthenticated
# local daemon instead of the task's API-key bundle.
_SDK_AUTH_PROVIDERS = frozenset(
    {
        "chatgpt",
        "github_copilot",
        "bedrock",
        "bedrock_converse",
        "vertex_ai",
        "vertex_ai_beta",
        "sagemaker",
        "ollama",
        "ollama_chat",
    }
)


def connection_configured(model, bundle):
    """Local readiness only; workload credentials are verified at the send boundary."""
    provider = model.split("/", 1)[0] if "/" in model else "openai"
    return bool(
        bundle.api_key
        or provider in _SDK_AUTH_PROVIDERS
        or provider in {"azure", "azure_ai", "databricks"}
    )


@dataclass(frozen=True, init=False)
class RoleBindings:
    _payload: str = field(repr=False)

    def __init__(
        self,
        model: str | None,
        bundle: LlmCredentialBundle,
        *,
        index_model: str | None = None,
        conversation_model: str | None = None,
        retrieval_model: str | None = None,
        model_table: dict | None = None,
        generation: dict | None = None,
        vision_model: str | None = None,
        vision_bundle: LlmCredentialBundle | None = None,
        vision_verified: bool = False,
    ):
        from ultrakb.config_validation import validate_role_generation

        generation = validate_role_generation(generation)
        models = {role: model for role in ROLES - {"vision"} if model is not None}
        if vision_model is not None:
            models["vision"] = vision_model
        if index_model is not None:
            models["document_index"] = index_model
        if conversation_model is not None:
            models["conversation_index"] = conversation_model
        if retrieval_model is not None:
            models.update(
                conversation_retrieval=retrieval_model, knowledge_retrieval=retrieval_model
            )
        if any(not isinstance(value, str) or not value.strip() for value in models.values()):
            raise ValueError("Role models must be nonempty strings")
        if model_table is None:
            from litellm.litellm_core_utils.get_model_cost_map import get_model_cost_map_source_info

            model_table = get_model_cost_map_source_info()
        object.__setattr__(
            self,
            "_payload",
            json.dumps(
                {
                    "models": models,
                    "credentials": asdict(bundle),
                    "model_table": model_table,
                    "generation": generation,
                    "vision_credentials": asdict(vision_bundle) if vision_bundle else None,
                    "vision_verified": vision_verified,
                }
            ),
        )

    def model(self, role: str) -> str:
        if role not in ROLES:
            raise ValueError(f"Unknown model role: {role}")
        models = json.loads(self._payload)["models"]
        if role not in models:
            raise ValueError(f"Model role {role} is not configured")
        return models[role]

    def generation_options(self, role: str) -> dict:
        self.model(role)
        return json.loads(self._payload)["generation"].get(role, {})

    def credentials(self, role: str | None = None) -> LlmCredentialBundle:
        values = json.loads(self._payload)
        if role == "vision":
            if values["vision_credentials"] is None or not values["vision_verified"]:
                raise ValueError("Vision connection has not passed image capability verification")
            return LlmCredentialBundle(**values["vision_credentials"])
        return LlmCredentialBundle(**values["credentials"])

    def configured(self, role: str) -> bool:
        return connection_configured(self.model(role), self.credentials(role))

    def validate_request_credentials(
        self, role: str, headers: Mapping[str, str], *, selected_auth: str | None = None
    ) -> None:
        """Reject implicit API-key fallback at the actual model-send boundary."""
        bundle = self.credentials(role)
        model = self.model(role)
        provider = model.split("/", 1)[0] if "/" in model else "openai"
        sdk_auth = provider in _SDK_AUTH_PROVIDERS
        # Azure also supports Entra/workload tokens. An API-key header here
        # would instead come from an uncaptured SDK/environment fallback.
        if provider in {"azure", "azure_ai"}:
            sdk_auth = "api-key" not in headers
        elif provider in {"ollama", "ollama_chat"}:
            captured_headers = {key.lower(): value for key, value in bundle.extra_headers.items()}
            sdk_auth = not headers.get("authorization") or headers.get("authorization") == (
                captured_headers.get("authorization")
            )
        if selected_auth is not None:
            sdk_auth = selected_auth == "sdk" and "api-key" not in headers
        if not bundle.api_key and not sdk_auth:
            raise litellm.AuthenticationError(
                message=(
                    "No API key was captured for this model task; "
                    "configure credentials and start a new task"
                ),
                model=model,
                llm_provider=provider,
            )

    def public_identity(self, roles=None) -> dict:
        values = json.loads(self._payload)
        selected = ROLES - {"vision"} if roles is None else set(roles)
        bundle = values["vision_credentials"] if selected == {"vision"} else values["credentials"]
        return {
            "models": {k: v for k, v in values["models"].items() if k in selected},
            "model_table": values["model_table"],
            "role_generation": {k: v for k, v in values["generation"].items() if k in selected},
            "timeout": bundle["timeout"] if bundle else None,
            "endpoint_fingerprint": hashlib.sha256(
                json.dumps(bundle["base_url"] if bundle else None, ensure_ascii=False).encode()
            ).hexdigest(),
        }
