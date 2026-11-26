"""Versioned template writes within the selected knowledge base's execution lease."""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ultrakb.docx_studio.template_store import template_paths
from ultrakb.docx_studio.templates import BUILTIN_TEMPLATE_ID, _validate_slug, inspect_docx_template
from ultrakb.storage.artifact_store import ArtifactStore
from ultrakb.storage.database import DatabaseIdentity

from .execution import ExecutionContext
from .storage_execution import begin_storage_operation
from .views import storage_scope


def _publish(
    root: Path, expected: DatabaseIdentity, files: dict[str, bytes | None], operation: str
) -> None:
    context = ExecutionContext(storage_identity=expected)
    with begin_storage_operation(root, context, operation):
        assert context.storage_execution is not None
        publication = storage_scope(root, expected).publication_id
        assert publication is not None
        store = ArtifactStore(root, expected)
        revisions = store.save_group(
            files,
            replace=True,
            execution_id=context.storage_execution.execution_id,
            evidence_publication_id=publication,
            check_cancelled=context.check_stop,
        )
        context._storage_result = "completed"
        for revision in revisions:
            store.sync(revision.path, revision_id=revision.revision_id)


def save_uploaded_template(
    root: Path,
    expected: DatabaseIdentity,
    *,
    template_id: str,
    display_name: str,
    filename: str,
    docx_bytes: bytes,
) -> dict[str, Any]:
    tid = _validate_slug(template_id, "模板 ID")
    if tid == BUILTIN_TEMPLATE_ID:
        raise ValueError("不能覆盖内置模板 ID")
    inspected = inspect_docx_template(docx_bytes)
    metadata = {
        "id": tid,
        "name": display_name.strip() or tid,
        "filename": Path(filename or f"{tid}.docx").name,
        "builtin": False,
        "mode": inspected["mode"],
        "placeholders": inspected["placeholders"],
        "headings": inspected["headings"],
        "table_count": inspected["table_count"],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    word, meta = template_paths(tid)
    _publish(
        root,
        expected,
        {word: docx_bytes, meta: json.dumps(metadata, ensure_ascii=False).encode()},
        "upload-docx-template",
    )
    return metadata


def delete_template(root: Path, expected: DatabaseIdentity, template_id: str) -> None:
    tid = _validate_slug(template_id, "模板 ID")
    if tid == BUILTIN_TEMPLATE_ID:
        raise ValueError("内置模板不可删除")
    word, meta = template_paths(tid)
    _publish(root, expected, {word: None, meta: None}, "delete-docx-template")
