"""Validate model plans before page generation; repair only the plan, at most once."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from json_repair import repair_json

from ultrakb.compilation_report import (
    CompilationIncomplete,
    active_validation_mode,
    report_compile_issue,
    report_diagnostic,
)
from ultrakb.validation_policy import (
    DiagnosticItem,
    PipelineStage,
    ValidationMode,
    ValidationSeverity,
    parse_validation_mode,
)

_ALLOWED_ITEM_KEYS = frozenset(
    {
        "name",
        "title",
        "type",
        "brief",
        "evidence_units",
        "reading_locations",
        "aliases",
    }
)
_ACTIONS = frozenset({"create", "update", "related"})


@dataclass
class PlanGroup:
    create: list[dict] = field(default_factory=list)
    update: list[dict] = field(default_factory=list)
    related: list[str] = field(default_factory=list)


@dataclass
class CompilePlan:
    concepts: PlanGroup
    entities: PlanGroup
    normalized: bool = False


class CompilePlanError(CompilationIncomplete):
    def __init__(self, detail: str, code: str):
        self.code, self.detail = code, detail
        super().__init__((code,), ("concepts", "entities"), detail)


def _record_plan_diagnostic(
    code: str,
    message: str,
    *,
    severity: ValidationSeverity = ValidationSeverity.AUTO_REPAIRED,
    repair_action: str | None = None,
    target_path: str | None = None,
) -> None:
    report_diagnostic(
        DiagnosticItem(
            code=code,
            severity=severity,
            stage=PipelineStage.COMPILING_PAGES.value,
            message=message,
            target_path=target_path,
            repair_action=repair_action,
        )
    )


def _normalize_plan_strict(
    parsed: object,
    *,
    existing: dict[str, set[str]],
    entity_types: frozenset[str],
    sanitize: Callable[[str], str],
    require_evidence: bool = False,
) -> CompilePlan:
    """Accept explicit actions and unambiguous legacy/new array forms, never discard items."""
    normalized = isinstance(parsed, list)
    actions = set(_ACTIONS)
    if isinstance(parsed, list):
        parsed = {"concepts": parsed}
    if not isinstance(parsed, dict):
        raise ValueError("plan must contain concepts/entities or legacy action keys")
    if not parsed or set(parsed) <= actions:
        parsed = {"concepts": parsed}
    elif set(parsed) & actions and set(parsed) <= actions | {
        "description",
        "brief",
        "content",
        "entities",
    }:
        parsed = {
            "concepts": {key: value for key, value in parsed.items() if key in actions},
            "entities": parsed.get("entities", {}),
        }
    if set(parsed) - {"concepts", "entities"}:
        raise ValueError("unknown or mixed top-level plan keys")
    groups: dict[str, PlanGroup] = {}
    for kind in ("concepts", "entities"):
        raw = parsed.get(kind, {})
        array = isinstance(raw, list)
        if array:
            normalized = True
            raw = {"create": raw}
        if not isinstance(raw, dict) or set(raw) - actions:
            raise ValueError(f"{kind} must contain only create/update/related arrays")
        group = PlanGroup()
        seen: set[str] = set()
        for action in ("create", "update", "related"):
            items = raw.get(action, [])
            if not isinstance(items, list):
                raise ValueError(f"{kind}.{action} must be an array")
            for index, item in enumerate(items):
                location = f"{kind}.{action}[{index}]"
                if action == "related":
                    name = item
                else:
                    if not isinstance(item, dict) or set(item) - _ALLOWED_ITEM_KEYS:
                        raise ValueError(
                            f"{location} must be a page object with name/title/type/brief"
                        )
                    name = item.get("name")
                if not isinstance(name, str) or not name.strip():
                    raise ValueError(f"{location}.name must be a nonempty string")
                slug = sanitize(name)
                if slug in seen:
                    raise ValueError(f"{location}: duplicate/conflicting action for {slug}")
                seen.add(slug)
                if action in {"update", "related"} and slug not in existing[kind]:
                    raise ValueError(f"{location}: {slug} does not exist; use create")
                if action == "create" and slug in existing[kind]:
                    raise ValueError(
                        f"{location}: {slug} already exists; specify update or related"
                    )
                if action == "related":
                    group.related.append(slug)
                    continue
                title = item.get("title", name)
                if not isinstance(title, str) or not title.strip():
                    raise ValueError(f"{location}.title must be a nonempty string")
                value: dict = {"name": slug, "title": title.strip()}
                if "aliases" in item:
                    from ultrakb.frontmatter import alias_values

                    value["aliases"] = alias_values(item["aliases"])
                if "reading_locations" in item:
                    from ultrakb.agent.source_windows import validate_reading_locations

                    value["reading_locations"] = validate_reading_locations(
                        item["reading_locations"]
                    )
                if require_evidence and "evidence_units" not in item:
                    raise ValueError(f"{location} requires evidence_units from the original source")
                if "evidence_units" in item:
                    from ultrakb.agent.compile_evidence import MAX_EVIDENCE_UNITS

                    units = item["evidence_units"]
                    if (
                        not isinstance(units, list)
                        or not 1 <= len(units) <= MAX_EVIDENCE_UNITS
                        or any(type(n) is not int or n < 1 for n in units)
                        or len(set(units)) != len(units)
                    ):
                        raise ValueError(
                            f"{location}.evidence_units requires 1-6 unique positive ordinals"
                        )
                    value["evidence_units"] = units
                if "brief" in item:
                    if not isinstance(item["brief"], str):
                        raise ValueError(f"{location}.brief must be a string")
                    value["brief"] = item["brief"]
                if kind == "entities":
                    entity_type = item.get("type", "other")
                    if not isinstance(entity_type, str) or entity_type not in entity_types:
                        raise ValueError(f"{location}.type must be one of {sorted(entity_types)}")
                    value["type"] = entity_type
                getattr(group, action).append(value)
        groups[kind] = group
    return CompilePlan(groups["concepts"], groups["entities"], normalized)


def _normalize_plan_lenient(
    parsed: object,
    *,
    existing: dict[str, set[str]],
    entity_types: frozenset[str],
    sanitize: Callable[[str], str],
    require_evidence: bool = False,
) -> CompilePlan:
    """Repair and isolate malformed plan items while preserving every valid proposal."""
    normalized = isinstance(parsed, list)
    if isinstance(parsed, list):
        parsed = {"concepts": parsed}
    if not isinstance(parsed, dict):
        raise ValueError("plan must contain concepts/entities or legacy action keys")
    raw_keys = set(parsed)
    if not parsed or raw_keys <= _ACTIONS:
        parsed = {"concepts": parsed}
    elif raw_keys & _ACTIONS and "concepts" not in parsed:
        extra_top = sorted(raw_keys - (_ACTIONS | {"description", "brief", "content", "entities"}))
        if extra_top:
            normalized = True
            _record_plan_diagnostic(
                "plan_extra_keys_ignored",
                f"忽略编译计划顶层多余键：{', '.join(extra_top)}",
                repair_action="ignored_top_level_extra_keys",
            )
        parsed = {
            "concepts": {key: value for key, value in parsed.items() if key in _ACTIONS},
            "entities": parsed.get("entities", {}),
        }
    else:
        extra_top = sorted(raw_keys - {"concepts", "entities"})
        if extra_top:
            normalized = True
            _record_plan_diagnostic(
                "plan_extra_keys_ignored",
                f"忽略编译计划顶层多余键：{', '.join(extra_top)}",
                repair_action="ignored_top_level_extra_keys",
            )
        parsed = {key: parsed[key] for key in ("concepts", "entities") if key in parsed}

    groups: dict[str, PlanGroup] = {}
    for kind in ("concepts", "entities"):
        raw = parsed.get(kind, {})
        if raw is None:
            raw = {}
        if isinstance(raw, list):
            normalized = True
            raw = {"create": raw}
        if not isinstance(raw, dict):
            normalized = True
            _record_plan_diagnostic(
                "plan_item_discarded",
                f"编译计划分组 {kind} 结构畸形，已跳过该分组",
                severity=ValidationSeverity.SOFT_WARNING,
                repair_action=f"discarded_malformed_group:{kind}",
            )
            groups[kind] = PlanGroup()
            continue
        extra_group = sorted(set(raw) - _ACTIONS)
        if extra_group:
            normalized = True
            _record_plan_diagnostic(
                "plan_extra_keys_ignored",
                f"忽略编译计划 {kind} 多余键：{', '.join(extra_group)}",
                repair_action=f"ignored_group_extra_keys:{kind}",
            )
        group = PlanGroup()
        seen: set[str] = set()
        for action in ("create", "update", "related"):
            items = raw.get(action, [])
            if items is None:
                items = []
            if not isinstance(items, list):
                normalized = True
                _record_plan_diagnostic(
                    "plan_item_discarded",
                    f"编译计划 {kind}.{action} 非数组，已跳过",
                    severity=ValidationSeverity.SOFT_WARNING,
                    repair_action=f"discarded_malformed_action:{kind}.{action}",
                )
                continue
            for index, item in enumerate(items):
                location = f"{kind}.{action}[{index}]"
                if action == "related":
                    if isinstance(item, dict) and isinstance(item.get("name"), str):
                        name = item["name"]
                        normalized = True
                    elif isinstance(item, str):
                        name = item
                    else:
                        normalized = True
                        _record_plan_diagnostic(
                            "plan_item_discarded",
                            f"丢弃畸形关联项 {location}",
                            severity=ValidationSeverity.SOFT_WARNING,
                            repair_action=f"discarded_item:{location}",
                        )
                        continue
                    if not name.strip():
                        normalized = True
                        _record_plan_diagnostic(
                            "plan_item_discarded",
                            f"丢弃空白关联项 {location}",
                            severity=ValidationSeverity.SOFT_WARNING,
                            repair_action=f"discarded_item:{location}",
                        )
                        continue
                    slug = sanitize(name)
                    if not slug or slug in seen:
                        normalized = True
                        _record_plan_diagnostic(
                            "plan_duplicate_item_skipped",
                            f"跳过重复关联项 {kind}/{slug}",
                            repair_action=f"skipped_duplicate:{kind}/{slug}",
                        )
                        continue
                    if slug not in existing[kind]:
                        normalized = True
                        _record_plan_diagnostic(
                            "plan_related_missing_dropped",
                            f"静默剔除不存在的关联目标 {kind}/{slug}",
                            repair_action=f"dropped_missing_related:{kind}/{slug}",
                        )
                        continue
                    seen.add(slug)
                    group.related.append(slug)
                    continue

                if isinstance(item, str) and item.strip():
                    item = {"name": item}
                    normalized = True
                if not isinstance(item, dict):
                    normalized = True
                    _record_plan_diagnostic(
                        "plan_item_discarded",
                        f"丢弃畸形规划项 {location}",
                        severity=ValidationSeverity.SOFT_WARNING,
                        repair_action=f"discarded_item:{location}",
                    )
                    continue
                extra_item = sorted(set(item) - _ALLOWED_ITEM_KEYS)
                if extra_item:
                    normalized = True
                    _record_plan_diagnostic(
                        "plan_extra_keys_ignored",
                        f"忽略规划项 {location} 多余键：{', '.join(extra_item)}",
                        repair_action=f"ignored_item_extra_keys:{location}",
                    )
                name = item.get("name")
                if not isinstance(name, str) or not name.strip():
                    fallback_name = item.get("title")
                    if isinstance(fallback_name, str) and fallback_name.strip():
                        name = fallback_name
                        normalized = True
                    else:
                        normalized = True
                        _record_plan_diagnostic(
                            "plan_item_discarded",
                            f"丢弃缺少有效 name 的规划项 {location}",
                            severity=ValidationSeverity.SOFT_WARNING,
                            repair_action=f"discarded_item:{location}",
                        )
                        continue
                slug = sanitize(name)
                if not slug:
                    normalized = True
                    _record_plan_diagnostic(
                        "plan_item_discarded",
                        f"丢弃无法规范化路径的规划项 {location}",
                        severity=ValidationSeverity.SOFT_WARNING,
                        repair_action=f"discarded_item:{location}",
                    )
                    continue
                if slug in seen:
                    normalized = True
                    _record_plan_diagnostic(
                        "plan_duplicate_item_skipped",
                        f"跳过重复规划项 {kind}/{slug}",
                        repair_action=f"skipped_duplicate:{kind}/{slug}",
                    )
                    continue
                seen.add(slug)
                target_action = action
                if action == "create" and slug in existing[kind]:
                    target_action = "update"
                    normalized = True
                    _record_plan_diagnostic(
                        "plan_action_repaired",
                        f"目标 {kind}/{slug} 已存在，自动将 create 纠偏为 update",
                        repair_action=f"create_to_update:{kind}/{slug}",
                        target_path=f"{kind}/{slug}.md",
                    )
                elif action == "update" and slug not in existing[kind]:
                    target_action = "create"
                    normalized = True
                    _record_plan_diagnostic(
                        "plan_action_repaired",
                        f"目标 {kind}/{slug} 尚未存在，自动将 update 纠偏为 create",
                        repair_action=f"update_to_create:{kind}/{slug}",
                        target_path=f"{kind}/{slug}.md",
                    )
                title = item.get("title", name)
                if not isinstance(title, str) or not title.strip():
                    title = name.strip()
                    normalized = True
                value: dict = {"name": slug, "title": title.strip()}
                if "aliases" in item:
                    from ultrakb.frontmatter import alias_values

                    try:
                        value["aliases"] = alias_values(item["aliases"], allow_scalar=True)
                    except ValueError:
                        normalized = True
                        _record_plan_diagnostic(
                            "plan_aliases_dropped",
                            f"忽略规划项 {kind}/{slug} 的非法 aliases 字段",
                            repair_action=f"dropped_invalid_aliases:{kind}/{slug}",
                            target_path=f"{kind}/{slug}.md",
                        )
                if "reading_locations" in item:
                    from ultrakb.agent.source_windows import validate_reading_locations

                    try:
                        value["reading_locations"] = validate_reading_locations(
                            item["reading_locations"]
                        )
                    except ValueError:
                        normalized = True
                        _record_plan_diagnostic(
                            "plan_reading_locations_dropped",
                            f"忽略规划项 {kind}/{slug} 的非法 reading_locations，回退原文检索",
                            repair_action=f"dropped_reading_locations:{kind}/{slug}",
                            target_path=f"{kind}/{slug}.md",
                        )
                if "evidence_units" in item:
                    from ultrakb.agent.compile_evidence import MAX_EVIDENCE_UNITS

                    raw_units = item["evidence_units"]
                    if isinstance(raw_units, list):
                        clean_units: list[int] = []
                        for unit in raw_units:
                            if type(unit) is int and unit >= 1 and unit not in clean_units:
                                clean_units.append(unit)
                                if len(clean_units) >= MAX_EVIDENCE_UNITS:
                                    break
                        if clean_units:
                            value["evidence_units"] = clean_units
                            if clean_units != raw_units:
                                normalized = True
                                _record_plan_diagnostic(
                                    "plan_evidence_units_repaired",
                                    f"已清洗规划项 {kind}/{slug} 的 evidence_units",
                                    repair_action=f"cleaned_evidence_units:{kind}/{slug}",
                                    target_path=f"{kind}/{slug}.md",
                                )
                        else:
                            normalized = True
                            _record_plan_diagnostic(
                                "plan_evidence_units_dropped",
                                f"规划项 {kind}/{slug} 的 evidence_units 无效，已忽略",
                                severity=ValidationSeverity.SOFT_WARNING,
                                repair_action=f"dropped_evidence_units:{kind}/{slug}",
                                target_path=f"{kind}/{slug}.md",
                            )
                    else:
                        normalized = True
                        _record_plan_diagnostic(
                            "plan_evidence_units_dropped",
                            f"规划项 {kind}/{slug} 的 evidence_units 非数组，已忽略",
                            severity=ValidationSeverity.SOFT_WARNING,
                            repair_action=f"dropped_evidence_units:{kind}/{slug}",
                            target_path=f"{kind}/{slug}.md",
                        )
                elif require_evidence:
                    normalized = True
                    _record_plan_diagnostic(
                        "plan_evidence_units_missing",
                        f"规划项 {kind}/{slug} 缺少 evidence_units，宽松模式保留该规划项",
                        severity=ValidationSeverity.SOFT_WARNING,
                        target_path=f"{kind}/{slug}.md",
                    )
                if "brief" in item:
                    if isinstance(item["brief"], str):
                        value["brief"] = item["brief"]
                    else:
                        normalized = True
                        value["brief"] = str(item["brief"])
                if kind == "entities":
                    entity_type = item.get("type", "other")
                    if not isinstance(entity_type, str) or entity_type not in entity_types:
                        fallback_type = (
                            "other"
                            if (not entity_types or "other" in entity_types)
                            else sorted(entity_types)[0]
                        )
                        normalized = True
                        _record_plan_diagnostic(
                            "plan_entity_type_fallback",
                            (
                                f"实体 {slug} 类型 {entity_type!r} 不在允许集合内，"
                                f"已回退为 {fallback_type!r}"
                            ),
                            repair_action=f"entity_type_to_{fallback_type}:{slug}",
                            target_path=f"entities/{slug}.md",
                        )
                        entity_type = fallback_type
                    value["type"] = entity_type
                getattr(group, target_action).append(value)
        groups[kind] = group
    return CompilePlan(groups["concepts"], groups["entities"], normalized)


def normalize_plan(
    parsed: object,
    *,
    existing: dict[str, set[str]],
    entity_types: frozenset[str],
    sanitize: Callable[[str], str],
    require_evidence: bool = False,
    policy: ValidationMode | str | None = None,
) -> CompilePlan:
    """Validate and normalize a compile plan under strict or lenient policy."""
    mode = (
        parse_validation_mode(policy)
        if policy is not None
        else active_validation_mode(ValidationMode.LENIENT)
    )
    if mode is ValidationMode.STRICT:
        return _normalize_plan_strict(
            parsed,
            existing=existing,
            entity_types=entity_types,
            sanitize=sanitize,
            require_evidence=require_evidence,
        )
    return _normalize_plan_lenient(
        parsed,
        existing=existing,
        entity_types=entity_types,
        sanitize=sanitize,
        require_evidence=require_evidence,
    )


def _strip_plan_fences(raw: str) -> tuple[str, bool]:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        body = cleaned.partition("\n")[2]
        if body.rstrip().endswith("```"):
            body = body.rstrip()[:-3].strip()
        return body.strip(), True
    return cleaned, False


def parse_compile_plan(
    raw: str,
    parse: Callable,
    *,
    validate_updates: Callable[[CompilePlan], str | None] | None = None,
    repaired: bool = False,
    policy: ValidationMode | str | None = None,
    **options,
) -> CompilePlan:
    """Receive one delivered plan, classifying invalid syntax, shape or reading scope."""
    mode = (
        parse_validation_mode(policy)
        if policy is not None
        else active_validation_mode(ValidationMode.LENIENT)
    )
    if not isinstance(raw, str):
        raise CompilePlanError("Plan response must be text", "concept_plan_unparseable")
    try:
        parsed = parse(raw)
    except ValueError as error:
        if mode is ValidationMode.STRICT:
            raise CompilePlanError(str(error), "concept_plan_unparseable") from error
        cleaned, stripped = _strip_plan_fences(raw)
        try:
            parsed = parse(cleaned)
        except ValueError:
            repaired_obj = repair_json(cleaned, return_objects=True)
            if not isinstance(repaired_obj, (dict, list)) or not repaired_obj:
                raise CompilePlanError(str(error), "concept_plan_unparseable") from error
            parsed = repaired_obj
        _record_plan_diagnostic(
            "plan_json_repaired",
            "编译计划 JSON 存在格式偏差，已自动剥离围栏或修复解析",
            repair_action="stripped_fences_and_repaired_json" if stripped else "repaired_json",
        )
    try:
        plan = normalize_plan(parsed, policy=mode, **options)
    except ValueError as error:
        raise CompilePlanError(str(error), "malformed_plan_items") from error
    diagnostic = validate_updates(plan) if validate_updates else None
    if diagnostic:
        raise CompilePlanError(diagnostic, "page_update_originals_unread")
    if repaired:
        report_compile_issue("compile_plan_repaired")
    elif plan.normalized:
        report_compile_issue("compile_plan_normalized")
    return plan


def plan_repair_message(error: CompilePlanError, raw: str) -> str:
    """The same pure correction is sent after one invalid plan, at most once."""
    if error.code == "page_update_originals_unread":
        return error.detail + "\nPrevious plan:\n" + raw
    return (
        "The previous JSON plan failed validation: "
        + error.detail
        + "\nReturn a corrected JSON plan with concepts and entities objects, each with "
        "create/update/related arrays. Use supported types and existing targets. "
        "Preserve valid proposals. Previous output:\n" + raw
    )


def request_compile_plan(
    request: Callable[[str | None], str],
    parse: Callable,
    *,
    validate_updates: Callable[[CompilePlan], str | None] | None = None,
    checkpoints=None,
    request_digest: str = "",
    policy: ValidationMode | str | None = None,
    **options,
) -> CompilePlan:
    mode = (
        parse_validation_mode(policy)
        if policy is not None
        else active_validation_mode(ValidationMode.LENIENT)
    )
    correction = None
    if checkpoints:
        cached = checkpoints.load("plan", request_digest)
        if cached is None and (reader := getattr(checkpoints, "accepted_plan", None)):
            if retained := reader():
                request_digest, cached = retained
        if cached is not None:
            try:
                return parse_compile_plan(
                    cached,
                    parse,
                    validate_updates=validate_updates,
                    policy=mode,
                    **options,
                )
            except CompilePlanError as error:
                checkpoints.record_failure("plan", request_digest, error.code)
                report_compile_issue(error.code, "concepts", "entities")
                raise
        reader = getattr(checkpoints, "retained_response", None)
        retained = (
            reader(
                "plan",
                request_digest,
                protocol="compile-plan-json",
                sections=(),
                stage="compile.concepts-plan",
            )
            if reader
            else None
        )
        if retained is not None:
            raw, origin = retained
            try:
                plan = parse_compile_plan(
                    raw, parse, validate_updates=validate_updates, policy=mode, **options
                )
            except CompilePlanError as error:
                correction = plan_repair_message(error, raw)
            else:
                checkpoints.save("plan", request_digest, raw, reused_response=origin)
                return plan
        if correction is None:
            checkpoints.require_generation("plan", request_digest)
    for attempt in range(1 if correction else 0, 2):
        if attempt and checkpoints:
            checkpoints.claim_repair("plan", request_digest)
        elif checkpoints:
            checkpoints.claim_generation("plan", request_digest, stage="compile.concepts-plan")
        raw = request(correction)
        if checkpoints:
            checkpoints.record_received_response(
                "plan",
                request_digest,
                raw,
                stage="compile.concepts-plan",
                response_protocol="compile-plan-json",
                expected_sections=(),
                code="response_received",
                attempt=attempt,
            )
        try:
            plan = parse_compile_plan(
                raw,
                parse,
                validate_updates=validate_updates,
                repaired=bool(attempt),
                policy=mode,
                **options,
            )
        except CompilePlanError as error:
            if checkpoints:
                checkpoints.record_invalid_response(
                    "plan",
                    request_digest,
                    raw,
                    stage="compile.concepts-plan",
                    response_protocol="compile-plan-json",
                    expected_sections=(),
                    code=error.code,
                    detail=error.detail,
                    attempt=attempt,
                )
            if attempt:
                if checkpoints:
                    checkpoints.record_failure("plan", request_digest, error.code)
                if mode is ValidationMode.LENIENT:
                    report_compile_issue("plan_skipped")
                    _record_plan_diagnostic(
                        "plan_skipped",
                        f"编译计划校验失败（{error.code}），宽松模式跳过衍生页规划并保留摘要发布",
                        severity=ValidationSeverity.SOFT_WARNING,
                        repair_action="skip_derived_page_plan",
                    )
                    return CompilePlan(PlanGroup(), PlanGroup(), normalized=True)
                report_compile_issue(error.code, "concepts", "entities")
                raise
            correction = plan_repair_message(error, raw)
        else:
            if checkpoints:
                checkpoints.save("plan", request_digest, raw)
            return plan
    raise AssertionError("Unreachable plan retry state")
