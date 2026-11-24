"""Cover native work IDs before any page is created when full planning overflows."""

from collections.abc import Callable

from ultrakb import frontmatter
from ultrakb.agent.compile_plan import CompilePlan, CompilePlanError, PlanGroup
from ultrakb.agent.planning_capacity import capacity_error
from ultrakb.agent.planning_work import PROTOCOL, json_message, request_json_work
from ultrakb.agent.source_windows import validate_reading_locations
from ultrakb.compilation_report import (
    active_validation_mode,
    report_compile_work,
    report_diagnostic,
)
from ultrakb.compile_checkpoints import digest
from ultrakb.model_tokenizer import ContextCapacityError
from ultrakb.validation_policy import (
    DEFAULT_VALIDATION_MODE,
    DiagnosticItem,
    PipelineStage,
    ValidationMode,
    ValidationSeverity,
    parse_validation_mode,
)

PARTITION_INSTRUCTION = """Plan candidate knowledge pages from this bounded source partition.
Navigation labels locate originals; they are not evidence. Keep all necessary concepts,
entities, prerequisites and conditions. Do not create pages yet or assume that a page
does not already exist: a later global identity pass scans the full frozen catalog.
Return JSON with coverage and candidates arrays. coverage has exactly one object per
work ID: {"id": "native node_id", "candidates": ["local candidate ID"], "reason": "decision"}.
Use an empty candidates array and a nonempty reason when no independent page is needed.
Each candidate is {"id": "local ID", "kind": "concepts or entities", "name": "slug",
"title": "page title", "brief": "meaning and proposed contribution", "type": "entity type",
"reading_locations": {"node_ids": ["native ID"]}}. Every candidate must be referenced
by coverage. Keep names with different meanings distinct; equivalent names may be
coordinated later. Existing source numbering and native positions remain unchanged.
Context entries are ancestors/neighbors, not additional required work IDs.
When work contains an original window, use its reading_locations, not the opaque
work ID as a node_id. Original window work IDs identify reader slices only.
"""


def partition_messages(system: dict, work: list[dict], context: list[dict], types: list[str]):
    return [
        system,
        {"role": "user", "content": PARTITION_INSTRUCTION + "\nEntity types: " + ", ".join(types)},
        json_message(f"Planning partition ({PROTOCOL}):", {"work": work, "context": context}),
    ]


def _coverage(
    value,
    work,
    *,
    types,
    sanitize,
    known_node_ids,
    policy: ValidationMode | str | None = None,
):
    mode = (
        parse_validation_mode(policy)
        if policy is not None
        else active_validation_mode(DEFAULT_VALIDATION_MODE)
    )
    lenient = mode is ValidationMode.LENIENT
    if (
        not isinstance(value, dict)
        or (not lenient and set(value) != {"coverage", "candidates"})
        or (lenient and not {"coverage", "candidates"} <= set(value))
    ):
        raise ValueError("Expected coverage and candidates arrays")
    receipts, candidates = value["coverage"], value["candidates"]
    if not isinstance(receipts, list) or not isinstance(candidates, list):
        raise ValueError("Expected coverage and candidates arrays")
    expected = {item["node_id"] for item in work}
    seen: set[str] = set()
    referenced: set[str] = set()
    clean_receipts: list[dict] = []
    for item in receipts:
        if not isinstance(item, dict):
            if lenient:
                continue
            raise ValueError("Invalid coverage receipt")
        identity = item.get("id")
        if not isinstance(identity, str) or identity not in expected or identity in seen:
            if lenient:
                report_diagnostic(
                    DiagnosticItem(
                        code="partition_coverage_unexpected_id_skipped",
                        severity=ValidationSeverity.SOFT_WARNING,
                        stage=PipelineStage.COMPILING_PAGES.value,
                        message=f"分区规划包含意外或重复的节点 ID {identity!r}，宽松模式已忽略",
                        repair_action="skipped_unexpected_coverage_id",
                    )
                )
                continue
            raise ValueError("Coverage contains an unexpected or duplicate native ID")
        seen.add(identity)
        raw_ids = item.get("candidates")
        if not isinstance(raw_ids, list) or any(not isinstance(i, str) for i in raw_ids):
            if lenient:
                raw_ids = (
                    [i for i in raw_ids if isinstance(i, str)] if isinstance(raw_ids, list) else []
                )
            else:
                raise ValueError(f"Invalid candidate references for {identity}")
        reason = item.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            if lenient:
                reason = "lenient_auto_placeholder: missing reason"
            else:
                raise ValueError(f"A coverage decision requires a reason for {identity}")
        referenced.update(raw_ids)
        clean_receipts.append({"id": identity, "candidates": list(raw_ids), "reason": reason})
    if seen != expected:
        missing_ids = sorted(expected - seen)
        if not lenient:
            raise ValueError(f"Missing coverage conclusion for native ID {missing_ids[0]}")
        for missing_id in missing_ids:
            clean_receipts.append(
                {
                    "id": missing_id,
                    "candidates": [],
                    "reason": "lenient_auto_placeholder: omitted by planner",
                }
            )
        report_diagnostic(
            DiagnosticItem(
                code="partition_coverage_missing_placeholder",
                severity=ValidationSeverity.SOFT_WARNING,
                stage=PipelineStage.COMPILING_PAGES.value,
                message=(
                    f"分区规划缺少 {len(missing_ids)} 个节点覆盖结论"
                    f"（{', '.join(missing_ids[:5])}），已自动占位继续"
                ),
                repair_action="synthesized_coverage_placeholder",
            )
        )
    result = []
    ids: set[str] = set()
    for candidate in candidates:
        if not isinstance(candidate, dict):
            if lenient:
                continue
            raise ValueError("Invalid candidate object")
        cid, kind = candidate.get("id"), candidate.get("kind")
        if (
            not isinstance(cid, str)
            or not cid
            or cid in ids
            or kind not in {"concepts", "entities"}
        ):
            if lenient:
                report_diagnostic(
                    DiagnosticItem(
                        code="partition_candidate_discarded",
                        severity=ValidationSeverity.SOFT_WARNING,
                        stage=PipelineStage.COMPILING_PAGES.value,
                        message=f"丢弃分区规划中畸形候选项 {cid!r}",
                        repair_action="discarded_malformed_candidate",
                    )
                )
                continue
            raise ValueError("Candidate IDs must be unique; kind must be concepts or entities")
        missing_text = [
            key
            for key in ("name", "title", "brief")
            if not isinstance(candidate.get(key), str) or not candidate[key].strip()
        ]
        if missing_text:
            if lenient:
                report_diagnostic(
                    DiagnosticItem(
                        code="partition_candidate_discarded",
                        severity=ValidationSeverity.SOFT_WARNING,
                        stage=PipelineStage.COMPILING_PAGES.value,
                        message=f"候选项 {cid} 缺少必填字段 {', '.join(missing_text)}，已跳过",
                        repair_action="discarded_incomplete_candidate",
                    )
                )
                continue
            raise ValueError(f"Candidate {cid} requires {missing_text[0]}")
        entity_type = candidate.get("type")
        if kind == "entities" and entity_type not in types:
            if not lenient:
                raise ValueError(f"Candidate {cid} requires a supported entity type")
            entity_type = "other" if (not types or "other" in types) else types[0]
            candidate = {**candidate, "type": entity_type}
            report_diagnostic(
                DiagnosticItem(
                    code="partition_entity_type_fallback",
                    severity=ValidationSeverity.AUTO_REPAIRED,
                    stage=PipelineStage.COMPILING_PAGES.value,
                    message=f"分区候选实体 {cid} 类型非法，已回退为 {entity_type!r}",
                    repair_action=f"entity_type_to_{entity_type}",
                )
            )
        location = candidate.get("reading_locations")
        if location is None:
            if all("original" in item for item in work):
                location = work[0]["reading_locations"]
            else:
                location = {"node_ids": [r["id"] for r in clean_receipts if cid in r["candidates"]]}
        try:
            validated_location = validate_reading_locations(location)
        except ValueError:
            if not lenient:
                raise
            validated_location = (
                work[0]["reading_locations"]
                if all("original" in item for item in work)
                else {
                    "node_ids": [
                        item["node_id"] for item in work if item["node_id"] in known_node_ids
                    ][:1]
                }
            )
            report_diagnostic(
                DiagnosticItem(
                    code="partition_location_repaired",
                    severity=ValidationSeverity.AUTO_REPAIRED,
                    stage=PipelineStage.COMPILING_PAGES.value,
                    message=f"候选项 {cid} 的 reading_locations 无效，已回退默认定位",
                    repair_action="fallback_reading_locations",
                )
            )
        if any(node not in known_node_ids for node in validated_location.get("node_ids", [])):
            if not lenient:
                raise ValueError(f"Candidate {cid} uses an unknown native node ID")
            kept_nodes = [n for n in validated_location.get("node_ids", []) if n in known_node_ids]
            if not kept_nodes:
                kept_nodes = [
                    item["node_id"] for item in work if item["node_id"] in known_node_ids
                ][:1]
            validated_location = {**validated_location, "node_ids": kept_nodes}
            report_diagnostic(
                DiagnosticItem(
                    code="partition_unknown_node_filtered",
                    severity=ValidationSeverity.AUTO_REPAIRED,
                    stage=PipelineStage.COMPILING_PAGES.value,
                    message=f"候选项 {cid} 包含未知节点 ID，已过滤为有效节点",
                    repair_action="filtered_unknown_node_ids",
                )
            )
        sanitized_name = sanitize(candidate["name"])
        if not sanitized_name:
            if lenient:
                continue
            raise ValueError(f"Candidate {cid} has no usable page name")
        aliases_payload: dict = {}
        if "aliases" in candidate:
            try:
                aliases_payload = {"aliases": frontmatter.alias_values(candidate["aliases"])}
            except ValueError:
                if not lenient:
                    raise
        ids.add(cid)
        result.append(
            {
                **candidate,
                "name": sanitized_name,
                "reading_locations": validated_location,
                **aliases_payload,
            }
        )
    if ids != referenced:
        if not lenient:
            raise ValueError("Coverage candidate references must match every candidate ID exactly")
        for receipt in clean_receipts:
            receipt["candidates"] = [c for c in receipt["candidates"] if c in ids]
        still_referenced = {c for r in clean_receipts for c in r["candidates"]}
        unreferenced = sorted(ids - still_referenced)
        if unreferenced and clean_receipts:
            clean_receipts[0]["candidates"].extend(unreferenced)
        report_diagnostic(
            DiagnosticItem(
                code="partition_coverage_refs_reconciled",
                severity=ValidationSeverity.SOFT_WARNING,
                stage=PipelineStage.COMPILING_PAGES.value,
                message="分区规划 coverage 与候选项引用不完全一致，宽松模式已自动对齐",
                repair_action="reconciled_coverage_candidate_refs",
            )
        )
    return {"coverage": clean_receipts, "candidates": result}


def _context(work: list[dict], nodes: list[dict]) -> list[dict]:
    by_id = {node["node_id"]: node for node in nodes}
    selected = {node["node_id"] for node in work}
    wanted = set()
    for index, node in enumerate(nodes):
        if node["node_id"] not in selected:
            continue
        parent = node.get("parent_node_id")
        chain = set()
        while parent in by_id and parent not in chain:
            chain.add(parent)
            wanted.add(parent)
            parent = by_id[parent].get("parent_node_id")
        if index:
            wanted.add(nodes[index - 1]["node_id"])
        if index + 1 < len(nodes):
            wanted.add(nodes[index + 1]["node_id"])
    return [node for node in nodes if node["node_id"] in wanted - selected]


def _split(work):
    """Prefer original parent-section boundaries, then divide the native order."""
    middle = len(work) // 2
    boundaries = [
        index
        for index in range(1, len(work))
        if work[index].get("parent_node_id") != work[index - 1].get("parent_node_id")
    ]
    cut = min(boundaries, key=lambda index: abs(index - middle)) if boundaries else middle
    return work[:cut], work[cut:]


def _original_work(window):
    if pages := window.get("page_spans"):
        location = {
            "pages": ",".join(str(page) for page in dict.fromkeys(p["page"] for p in pages))
        }
    elif blocks := window.get("block_range"):
        location = {"blocks": ",".join(map(str, blocks))}
    elif cells := window.get("cell_range"):
        location = {"cells": ":".join(cells) if isinstance(cells, list) else cells}
    else:
        spans = window.get("source_spans", [])
        start = min((span[0] for span in spans), default=window.get("selection_offset", 0))
        end = max((span[1] for span in spans), default=start + len(window["content"]))
        location = {"chars": f"{start}:{end}"}
    return {"node_id": digest(window), "reading_locations": location, "original": window}


def partitioned_plan(
    *,
    system: dict,
    windows,
    fits: Callable,
    send: Callable,
    entity_types: list[str],
    sanitize: Callable,
    checkpoints=None,
    wiki_dir=None,
) -> CompilePlan:
    """Produce a complete, globally coordinated plan from bounded persisted work."""
    # CompileSourceWindows exposes a flat native order while retaining each
    # node's children. Traversing that list recursively would duplicate IDs.
    parents = {
        child.get("node_id"): node.get("node_id")
        for node in windows.navigation
        for child in node.get("nodes", [])
    }
    nodes = []
    for node in windows.navigation:
        item = {k: node[k] for k in ("node_id", "title", "start_index", "end_index") if k in node}
        if parent := parents.get(node.get("node_id")):
            item["parent_node_id"] = parent
        nodes.append(item)
    ids = [node.get("node_id") for node in nodes]
    if any(not isinstance(i, str) or not i for i in ids) or len(ids) != len(set(ids)):
        raise ContextCapacityError("Partition planning requires unique retained native node IDs")
    identity = windows.original_identity()
    candidates = []
    completed = splits = 0
    pending = len(nodes)

    def progress(*, in_flight=0):
        report_compile_work(
            "planning", completed=completed, pending=pending, in_flight=in_flight, splits=splits
        )

    def complete(work, path):
        nonlocal completed, pending, splits
        context = _context(work, nodes) if nodes else []
        messages = partition_messages(system, work, context, entity_types)
        key = "candidates:" + digest([identity, path, work])
        signature = digest([PROTOCOL, identity, path, work])
        split = checkpoints.load("plan-split:" + key, signature) if checkpoints else None
        if not split:
            try:
                progress(in_flight=1)
                result = request_json_work(
                    messages,
                    key=key,
                    stage="concepts-plan-partition",
                    send=send,
                    fits=fits,
                    checkpoints=checkpoints,
                    identity=identity,
                    validate=lambda value: _coverage(
                        value,
                        work,
                        types=entity_types,
                        sanitize=sanitize,
                        known_node_ids=set(ids),
                    ),
                )
            except ContextCapacityError:
                pass
            except CompilePlanError:
                if len(work) < 2:
                    raise
            else:
                candidates.extend(
                    {**candidate, "id": digest([key, candidate["id"]])}
                    for candidate in result["candidates"]
                )
                completed += len(work)
                pending -= len(work)
                progress()
                return
        if len(work) < 2:
            raise capacity_error(
                f"Native planning work {work[0]['node_id']} with required ancestors/neighbor "
                "context cannot fit captured capacity. The original and checkpoints are retained.",
                fits,
            )
        children = _split(work)
        splits += 1
        progress()
        if checkpoints and not split:
            checkpoints.save("plan-split:" + key, signature, {"children": ["0", "1"]})
        for index, child in enumerate(children):
            complete(child, f"{path}.{index}")

    if nodes:
        progress()
        complete(nodes, "navigation")
    else:

        def fits_original(window):
            work = [_original_work(window)]
            return fits(partition_messages(system, work, [], entity_types))

        originals = list(windows.iter_document_windows(fits=fits_original))
        pending = len(originals)
        progress()
        for index, window in enumerate(originals):
            work = [_original_work(window)]
            complete(work, f"original.{index}")
    if not candidates:
        return CompilePlan(PlanGroup(), PlanGroup())
    from ultrakb.agent.planning_identity import coordinate_candidates

    def resolve_locations(location):
        if set(location) - {"node_ids", "offset", "part"}:
            return {
                key: value for key, value in location.items() if key not in {"node_ids", "offset"}
            }
        requested = set(location.get("node_ids", []))
        selected = set(requested)
        for node in nodes:
            if node.get("parent_node_id") in selected:
                selected.add(node["node_id"])
        ranges = [
            f"{node['start_index']}-{node['end_index']}"
            for node in nodes
            if node["node_id"] in selected
        ]
        key = "blocks" if windows.original_path.endswith(".content.json") else "pages"
        return {key: ",".join(ranges)}

    return coordinate_candidates(
        candidates,
        wiki_dir=wiki_dir or windows.wiki,
        system=system,
        fits=fits,
        send=send,
        checkpoints=checkpoints,
        identity=identity,
        sanitize=sanitize,
        resolve_locations=resolve_locations,
    )
