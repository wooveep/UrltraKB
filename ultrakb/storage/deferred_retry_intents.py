"""Durable page selection for an import intent that retries a published unit."""

from pydantic import BaseModel, ConfigDict, Field

from ultrakb.source_records import RelativePath, ViewId

DEFERRED_RETRY_SCHEMA = (
    """CREATE TABLE ukb_deferred_retry_intents (
        intent_id TEXT PRIMARY KEY REFERENCES ukb_import_intents(intent_id) ON DELETE CASCADE,
        scope_json TEXT NOT NULL CHECK (json_valid(scope_json))
    )""",
)


class DeferredRetryScope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    view_id: ViewId
    page_paths: tuple[RelativePath, ...] = Field(min_length=1, max_length=256)


def read_deferred_retry(connection, intent_id: str) -> DeferredRetryScope | None:
    row = connection.execute(
        "SELECT scope_json FROM ukb_deferred_retry_intents WHERE intent_id = ?", (intent_id,)
    ).fetchone()
    return DeferredRetryScope.model_validate_json(row[0]) if row else None
