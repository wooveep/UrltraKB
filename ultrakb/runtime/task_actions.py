"""Human-requested retry plans reconcile facts without replaying whole batches."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from ultrakb.application.knowledge_bases import get_kb_list
from ultrakb.locks import kb_read_lock
from ultrakb.runtime.records import read_receipt
from ultrakb.runtime.tasks import TaskManager


@dataclass(frozen=True)
class RetryPreview:
    task_id: str
    kb_dir: str
    operation: str
    version: str
    indices: tuple[int, ...]
    retained: tuple[str, ...]
    missing: tuple[str, ...]
    reason: str | None = None

    @property
    def allowed(self) -> bool:
        return self.reason is None and bool(self.indices)


class InvalidRetrySelection(ValueError):
    """The requested units are outside the reviewed retry scope."""


def preview_retry(manager: TaskManager, task_id: str) -> RetryPreview:
    view, requests, identities = manager.retry_inputs(task_id)
    root = Path(view.kb_dir)
    if not (root / ".ultrakb/config.yaml").is_file():
        raise ValueError("任务所属知识库已移动或不可用，请重新打开知识库")
    with kb_read_lock(root / ".ultrakb"):
        get_kb_list(root)  # Shared recovery barrier and registry shape validation.
        results = []
        for identity in identities:
            result = read_receipt(manager.receipt_dir, identity)
            if result is None:
                break
            results.append(result)
        reason = None
        if len(results) < len(view.results):
            reason = "结果凭据缺失或损坏。请先检查任务成果和诊断，不能据此重复执行。"
        elif (
            view.state == "interrupted"
            and len(results) < view.total
            and not view.queued_retry_recoverable
        ):
            reason = "上次执行仍有未能确认的成果。请检查产物后从相应操作界面重新发起。"
        elif not requests:
            reason = "历史只保存结果摘要。请从相应操作界面重新输入请求并发起新任务。"
        indices = tuple(
            index
            for index in range(view.total)
            if index >= len(results)
            or results[index].status in {"failed", "stopped", "blocked", "partial"}
        )
        if not indices and reason is None:
            reason = "所有执行单元已有完成或跳过结果。可从相应操作界面发起新的请求。"
        references = tuple(dict.fromkeys(path for result in results for path in result.resources))
        retained = tuple(path for path in references if Path(path).exists())
        missing = tuple(path for path in references if path not in retained)
        version = hashlib.sha256(
            json.dumps(
                {
                    "view": view.summary(),
                    "receipts": [result.summary() for result in results],
                    "retained": retained,
                    "missing": missing,
                },
                sort_keys=True,
            ).encode()
        ).hexdigest()
        return RetryPreview(
            task_id, str(root), view.operation, version, indices, retained, missing, reason
        )


def retry_task(
    manager: TaskManager, preview: RetryPreview, *, indices: Sequence[int] | None = None
) -> str:
    """Create a new task after rechecking the reviewed outcomes and KB health."""
    current = preview_retry(manager, preview.task_id)
    if current.version != preview.version or current.indices != preview.indices:
        raise ValueError("任务成果已变化，请重新查看重试预览")
    if not current.allowed:
        raise ValueError(current.reason)
    selected_indices = current.indices if indices is None else tuple(sorted(set(indices)))
    invalid = set(selected_indices).difference(current.indices)
    if not selected_indices or invalid:
        raise InvalidRetrySelection(f"Invalid retry indices: {sorted(invalid)}")
    view, requests, identities = manager.retry_inputs(preview.task_id)
    from ultrakb.runtime.requests import GenerateArtifact

    selected = []
    for index in selected_indices:
        request = requests[index]
        if isinstance(request, GenerateArtifact) and index < len(view.results):
            execution = (view.results[index].generation or {}).get("execution_id")
            if request.resume_execution_id is None and execution is not None:
                request = replace(request, resume_execution_id=execution)
        selected.append(request)
    # submit creates new identities and a fresh, initially absent snapshot.
    # Original overwrite/CAS conditions stay attached to each retained request.
    return manager.submit(
        Path(current.kb_dir),
        selected,
        retry_of=preview.task_id,
        expected_kb_generation=identities[selected_indices[0]].generation,
    )


def requests_for(
    preview: object,
    view_id: str | None,
    *,
    retry_failed_response: bool = False,
) -> tuple[object, ...]:
    """Translate a reviewed document batch preview into concrete runtime requests."""
    from ultrakb.runtime.requests import RecompileDocument, RetrySource, RetryWorksheet

    action = getattr(preview, "action", None)
    if action == "retry":
        return tuple(
            RetryWorksheet(
                target.identity.value,
                target.unit_id,
                source_revision_id=target.source_revision_id,
                unit_revision_id=target.unit_revision_id,
                view_id=view_id,
                retry_failed_response=retry_failed_response and target.failed_summary,
            )
            if target.worksheet
            else RetrySource(
                target.identity.value,
                source_revision_id=target.source_revision_id,
                unit_revision_id=target.unit_revision_id,
                view_id=view_id,
                retry_failed_response=retry_failed_response and target.failed_summary,
            )
            for target in getattr(preview, "retry_targets", ())
        )
    version = getattr(preview, "version", None)
    assert version is not None
    return tuple(
        RecompileDocument(target.file_hash, version, view_id=view_id, unit_id=target.unit_id)
        for target in getattr(preview, "targets", ())
    )
