"""Retry selected deferred pages from the published source revision."""

from collections import defaultdict
from typing import Literal

from ultrakb.ingest_result import IngestResult
from ultrakb.storage.catalog_store import CatalogStore
from ultrakb.storage.diagnostics_store import DiagnosticsStore

from .diagnostics import deferred_page_candidates
from .source_retry import RetryTargetChanged
from .storage_compilation import recompile_stored
from .storage_ingestion import confirm_import_usage
from .views import published_scope


async def retry_deferred_pages(
    scope,
    source_id,
    paths,
    *,
    context,
    source_revision_id=None,
    unit_id=None,
    unit_revision_id=None,
    deferred_unit_revisions=(),
    claimed_work=None,
) -> IngestResult:
    root, identity = scope.kb_dir, scope.knowledge.identity
    catalog = CatalogStore(root, identity)
    source = catalog.source(source_id)
    if source.removed or source.contribution_empty:
        raise RetryTargetChanged("资料已移除或排除，请重新查看待补页。")
    if source_revision_id is not None and source.revision_id != source_revision_id:
        raise RetryTargetChanged("待补页对应的资料版本已变化，请重新查看诊断。")

    diagnostics = DiagnosticsStore(root, identity)
    if len(set(paths)) != len(paths):
        raise RetryTargetChanged("待补页已变化，请重新查看诊断。")
    rows = tuple(
        row
        for row in diagnostics.list_deferred_pages(source_id, status=None, current_only=True)
        if (unit_id is None or row.unit_id == unit_id)
        and (unit_revision_id is None or row.unit_revision_id == unit_revision_id)
        and row.status != "dismissed"
    )
    if deferred_unit_revisions:
        by_target = {(row.page_path, row.unit_revision_id): row for row in rows}
        if {path for path, _ in deferred_unit_revisions} != set(paths) or any(
            target not in by_target for target in deferred_unit_revisions
        ):
            raise RetryTargetChanged("待补页对应的处理版本已变化，请重新查看诊断。")
        records = [by_target[target] for target in deferred_unit_revisions]
    else:
        by_path = deferred_page_candidates(rows)
        if any(path not in by_path for path in paths):
            if unit_id is not None or unit_revision_id is not None:
                raise RetryTargetChanged("待补页对应的处理版本已变化，请重新查看诊断。")
            raise RetryTargetChanged("待补页已变化，请重新查看诊断。")
        records = [row for path in paths for row in by_path[path]]

    active_revisions = set(scope.knowledge.unit_revisions())
    units = {unit.unit_id: unit for unit in catalog.source_units(source_id)}
    selected = defaultdict(list)
    for record in records:
        if record.status == "resolved" and record.unit_revision_id is None:
            continue
        unit = units.get(record.unit_id) if record.unit_id else None
        if (
            unit is None
            or unit.unit_revision_id != record.unit_revision_id
            or unit.unit_revision_id not in active_revisions
            or unit.source_revision_id != source.revision_id
        ):
            raise RetryTargetChanged("待补页对应的资料版本已变化，请重新查看诊断。")
        if record.status == "pending" or claimed_work is not None:
            selected[unit.unit_id].append(record.page_path)

    if not selected:
        return IngestResult(
            source.source_key, "skipped", (), source_id=source_id, message="所选页面已补全。"
        )

    results = []
    for selected_unit, page_paths in selected.items():
        current = published_scope(root, view_id=scope.view_id)
        result = await recompile_stored(
            current,
            source_id,
            unit_id=selected_unit,
            context=context,
            version=None,
            model=None,
            max_concurrency=None,
            deferred_page_paths=tuple(page_paths),
            expected_unit_revision=units[selected_unit].unit_revision_id,
            claimed_work=claimed_work,
        )
        results.append(result)
        if result.status == "stopped":
            break

    outstanding = diagnostics.list_deferred_pages(source_id, status="pending", current_only=True)
    published = any(result.status == "compiled" for result in results)
    status: Literal["stopped", "partial", "added", "blocked", "skipped"] = (
        "stopped"
        if results[-1].status == "stopped"
        else "partial"
        if published and outstanding
        else "added"
        if published
        else "skipped"
        if all(result.status == "skipped" for result in results)
        else "blocked"
    )
    result = IngestResult(
        source.source_key,
        status,
        (),
        source_id=source_id,
        source_revision_id=source.revision_id,
        units=tuple(unit for result in results for unit in result.units),
        quality=tuple(dict.fromkeys(code for result in results for code in result.quality)),
        unfinished=tuple(dict.fromkeys(item for result in results for item in result.unfinished)),
        message=next(
            (result.message for result in reversed(results) if result.message),
            f"待补页剩余 {len(outstanding)} 个。" if outstanding else "待补页已提交。",
        ),
        publication_id=next(
            (result.version for result in reversed(results) if result.status == "compiled"), None
        ),
    )
    return confirm_import_usage(result, context, root, identity)
