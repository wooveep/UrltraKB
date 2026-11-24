"""Temporary Markdown block edits; this module computes pages and performs no I/O."""

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass

from json_repair import repair_json

from ultrakb import frontmatter
from ultrakb.agent.page_response import PageResponseError, load_protocol_json, parse_page
from ultrakb.compilation_report import active_validation_mode, report_diagnostic
from ultrakb.content_blocks import markdown_layout
from ultrakb.validation_policy import (
    DiagnosticItem,
    PipelineStage,
    ValidationMode,
    ValidationSeverity,
    parse_validation_mode,
)


def _literal_blocks(parts: list[str]) -> Counter[str]:
    return Counter(
        token.content
        for part in parts
        for token in markdown_layout(part)[0]
        if token.type in {"fence", "code_block"}
    )


@dataclass(frozen=True)
class UnchangedPage:
    base_sha256: str
    reason: str


class PageUpdate:
    def __init__(
        self,
        original: str,
        *,
        known_targets: set[str] | None = None,
        allowed_types: frozenset[str] | None = None,
        allowed_blocks: frozenset[str] | None = None,
        allow_metadata: bool = True,
        source_ranges: tuple[str, ...] | None = None,
        preserved_fragments: tuple[str, ...] = (),
        policy: ValidationMode | str | None = None,
    ) -> None:
        self.original = original
        self.known_targets = known_targets
        self.allowed_types = allowed_types
        self.allowed_blocks = allowed_blocks
        self.allow_metadata = allow_metadata
        self.source_ranges = source_ranges
        self.preserved_fragments = preserved_fragments
        self.policy: ValidationMode | None = (
            parse_validation_mode(policy) if policy is not None else None
        )
        self.digest = hashlib.sha256(original.encode("utf-8")).hexdigest()
        parts = frontmatter.split(original)
        self.body = parts[1] if parts else original
        if source_ranges is not None:
            from ultrakb.agent.page_figures import split_gallery

            # The application preserves versioned galleries after applying body edits.
            # Their serialized records are not editable Markdown blocks.
            self.body, _ = split_gallery(self.body)
        if any(
            not isinstance(text, str) or not text or text not in self.body
            for text in preserved_fragments
        ):
            raise ValueError("Preserved fragments must occur in the captured page body")
        tokens, offsets = markdown_layout(self.body)
        spans = sorted(
            {
                (offsets[token.map[0]], offsets[token.map[1]])
                for token in tokens
                if token.level == 0 and token.map
            }
        )
        self.blocks = {f"b{ordinal}": span for ordinal, span in enumerate(spans, 1)}

    def request(self) -> dict:
        """Expose request-local anchors, not persistent Wiki identifiers."""
        return {
            "base_sha256": self.digest,
            "description": frontmatter.parse(self.original).get("description", ""),
            "type": frontmatter.parse(self.original).get("type", ""),
            **(
                {"allowed_types": sorted(self.allowed_types)}
                if self.allowed_types is not None
                else {}
            ),
            **(
                {"preserved_fragments": list(self.preserved_fragments)}
                if self.preserved_fragments
                else {}
            ),
            "blocks": [
                {"id": identity, "text": self.body[start:end]}
                for identity, (start, end) in self.blocks.items()
                if self.allowed_blocks is None or identity in self.allowed_blocks
            ],
        }

    def message(self) -> dict:
        if self.allowed_blocks is not None and not self.allowed_blocks:
            fields = ["description", "type"] if self.allow_metadata else []
            return {
                "role": "user",
                "content": "Temporary editable page blocks:\n"
                + json.dumps(
                    {
                        **self.request(),
                        "editing_scope": {"body": "read_only", "metadata": fields},
                    },
                    ensure_ascii=False,
                )
                + "\n\nThis is a metadata-only coordination request. No body block is editable. "
                "Return one JSON object. For a necessary metadata change use status=updated, "
                "the supplied base_sha256, the changed description and/or type, and edits=[]. "
                "Do not generate body text, content, block IDs or body edits. Metadata must "
                "reflect the whole page's applicability using the supplied originals and "
                "accumulated contributions; do not generalize a source-local condition. "
                "When source_ranges are required, select only supplied range IDs for this "
                "batch. To retain the accumulated draft use only status=unchanged, "
                "base_sha256 and a nonempty reason. Unread necessary content cannot establish "
                "unchanged. If no metadata fields are editable, return unchanged.",
            }
        return {
            "role": "user",
            "content": "Temporary editable page blocks:\n"
            + json.dumps(self.request(), ensure_ascii=False)
            + "\n\nReturn one JSON object. For changes use status=updated, base_sha256, "
            "optional description/type, and edits. Omit page metadata unless the supplied "
            "originals establish its applicability to the whole page. Omission or the original "
            "value proposes no metadata change. Metadata-only changes may use empty edits. "
            "If the supplied originals "
            "show that the proposed contribution is already covered or needs only navigation, "
            "use only status=unchanged, base_sha256 and a nonempty reason explaining this "
            "decision for the proposed contribution. Unread necessary content cannot establish "
            "unchanged. The captured page is an editable draft, not verified evidence. "
            "Each edit has block_id, operation (replace, insert_before, "
            "insert_after, delete), and content (omit content for delete). Include "
            "complete Markdown paragraphs with their required separators. Incorporate "
            "all necessary new knowledge across any number of blocks. Use the supplied "
            "original contexts to support changes, deletions and wider applicability. "
            "Retain source conditions outside these contexts. When an existing statement "
            "cannot be uniquely targeted, insert a separately attributed paragraph. "
            "The application retains every unedited byte and appends navigation. "
            "If preserved_fragments are supplied, retain those human additions verbatim, "
            "including when editing a paragraph that contains them. They are annotations, "
            "not original-source evidence.",
        }

    def require_current(self, current: str) -> None:
        """Reject a changed human page before attempting to repair generated edits."""
        if current != self.original:
            raise PageResponseError(
                "page_update_stale", "The captured page changed during generation"
            )

    def _safe_append_fallback(
        self,
        response: str,
        *,
        parsed: dict | None = None,
        source_label: str | None = None,
        reason: str = "块级更新校验失败",
    ) -> dict | UnchangedPage:
        """Preserve the captured human body verbatim and append extracted new material."""
        extracted_parts: list[str] = []
        if isinstance(parsed, dict):
            raw_edits = parsed.get("edits")
            if isinstance(raw_edits, list):
                for edit in raw_edits:
                    if (
                        isinstance(edit, dict)
                        and edit.get("operation") != "delete"
                        and isinstance(edit.get("content"), str)
                        and edit["content"].strip()
                    ):
                        extracted_parts.append(edit["content"].strip())
            if not extracted_parts:
                for key in ("content", "text", "summary"):
                    candidate = parsed.get(key)
                    if isinstance(candidate, str) and candidate.strip():
                        extracted_parts.append(candidate.strip())
                        break
        else:
            cleaned = response.strip()
            if cleaned.startswith("```"):
                cleaned = cleaned.partition("\n")[2]
                if cleaned.rstrip().endswith("```"):
                    cleaned = cleaned.rstrip()[:-3]
                cleaned = cleaned.strip()
            if cleaned and not cleaned.startswith("{"):
                extracted_parts.append(cleaned)

        addition = "\n\n".join(extracted_parts).strip()
        if not addition:
            report_diagnostic(
                DiagnosticItem(
                    code="page_update_fallback_unchanged",
                    severity=ValidationSeverity.SOFT_WARNING,
                    stage=PipelineStage.COMPILING_PAGES.value,
                    message=f"{reason}且未提取到有效补充内容，已保留原人工正文不变",
                    repair_action="preserve_original_unchanged",
                )
            )
            return UnchangedPage(
                self.digest,
                "Fallback preserved original page because update payload had no usable additions",
            )
        # Close any unclosed fenced code block in the addition so it cannot swallow later text.
        fence_lines = re.findall(r"^[ \t]*(`{3,}|~{3,})", addition, re.MULTILINE)
        if len(fence_lines) % 2 == 1:
            addition = addition + "\n```"
        if self.known_targets is not None:
            from ultrakb.lint import strip_ghost_wikilinks

            addition = strip_ghost_wikilinks(addition, self.known_targets)[0]
        newline = "\r\n" if "\r\n" in self.body else "\n"
        heading = f"## 补充来源（{source_label}）" if source_label else "## 补充更新"
        merged_body = (
            self.body.rstrip("\r\n")
            + f"{newline}{newline}{heading}{newline}{newline}"
            + addition.replace("\r\n", "\n").replace("\n", newline)
            + newline
        )
        description = self.request()["description"]
        if (
            isinstance(parsed, dict)
            and isinstance(parsed.get("description"), str)
            and self.allow_metadata
        ):
            description = parsed["description"]
        page: dict = {"description": description, "content": merged_body}
        if self.source_ranges is not None:
            raw_ranges = parsed.get("source_ranges") if isinstance(parsed, dict) else None
            valid_ranges = (
                [r for r in raw_ranges if isinstance(r, str) and r in self.source_ranges]
                if isinstance(raw_ranges, list)
                else []
            )
            page["source_ranges"] = list(dict.fromkeys(valid_ranges))
        report_diagnostic(
            DiagnosticItem(
                code="page_update_safe_append_fallback",
                severity=ValidationSeverity.AUTO_REPAIRED,
                stage=PipelineStage.COMPILING_PAGES.value,
                message=f"{reason}，已安全回退为保留原人工正文并追加新来源小节",
                repair_action="preserve_body_and_append_section",
            )
        )
        return page

    def apply(
        self,
        response: str,
        *,
        current: str,
        policy: ValidationMode | str | None = None,
        source_label: str | None = None,
    ) -> dict | UnchangedPage:
        self.require_current(current)
        mode = (
            parse_validation_mode(policy)
            if policy is not None
            else (
                self.policy
                if self.policy is not None
                else active_validation_mode(ValidationMode.LENIENT)
            )
        )
        if mode is ValidationMode.STRICT:
            return self._apply_strict(response)
        cleaned = response.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.partition("\n")[2]
            if cleaned.rstrip().endswith("```"):
                cleaned = cleaned.rstrip()[:-3]
            cleaned = cleaned.strip()
        parsed_obj: dict | None = None
        try:
            candidate = load_protocol_json(cleaned)
        except ValueError:
            candidate = (
                repair_json(cleaned, return_objects=True) if cleaned.startswith("{") else None
            )
        if isinstance(candidate, dict):
            parsed_obj = candidate
            if parsed_obj.get("status") == "unchanged":
                reason = parsed_obj.get("reason")
                if not isinstance(reason, str) or not reason.strip():
                    reason = "No changes required"
                return UnchangedPage(self.digest, reason)
            # Sanitize minor drift before trying exact block application.
            normalized = dict(parsed_obj)
            if normalized.get("base_sha256") != self.digest:
                normalized["base_sha256"] = self.digest
                report_diagnostic(
                    DiagnosticItem(
                        code="page_update_base_hash_repaired",
                        severity=ValidationSeverity.AUTO_REPAIRED,
                        stage=PipelineStage.COMPILING_PAGES.value,
                        message="块级更新缺少或偏离 base_sha256，已基于当前页面快照对齐",
                        repair_action="aligned_base_sha256",
                    )
                )
            allowed_keys = {
                "status",
                "base_sha256",
                "description",
                "type",
                "edits",
                "source_ranges",
            }
            extra_keys = set(normalized) - allowed_keys
            for key in extra_keys:
                normalized.pop(key, None)
            if self.source_ranges is not None:
                raw_ranges = normalized.get("source_ranges")
                if isinstance(raw_ranges, list):
                    normalized["source_ranges"] = list(
                        dict.fromkeys(
                            r for r in raw_ranges if isinstance(r, str) and r in self.source_ranges
                        )
                    )
                else:
                    normalized["source_ranges"] = []
            if "type" in normalized and self.allowed_types is not None:
                if not isinstance(normalized["type"], str):
                    normalized.pop("type", None)
                else:
                    lowered = normalized["type"].strip().lower()
                    if (
                        lowered not in self.allowed_types
                        and lowered != self.request()["type"].strip().lower()
                    ):
                        normalized["type"] = (
                            "other" if "other" in self.allowed_types else self.request()["type"]
                        )
            try:
                return self._apply_strict(json.dumps(normalized, ensure_ascii=False))
            except PageResponseError as error:
                if error.code == "page_update_stale":
                    raise
                return self._safe_append_fallback(
                    response, parsed=parsed_obj, source_label=source_label, reason=str(error)
                )
        return self._safe_append_fallback(
            response, parsed=None, source_label=source_label, reason="块级更新响应非有效 JSON"
        )

    def _apply_strict(self, response: str) -> dict | UnchangedPage:
        try:
            obj = load_protocol_json(
                response.strip().removeprefix("```json").removesuffix("```").strip()
            )
        except ValueError as error:
            raise PageResponseError(
                "page_update_invalid", "Return a valid block-edit JSON object"
            ) from error
        if not isinstance(obj, dict):
            raise PageResponseError("page_update_invalid", "Use a declared update result object")
        if obj.get("base_sha256") != self.digest:
            raise PageResponseError(
                "page_update_invalid", "base_sha256 must match the captured page"
            )
        status = obj.get("status", "updated")
        if status == "unchanged":
            reason = obj.get("reason")
            if (
                set(obj) != {"status", "base_sha256", "reason"}
                or not isinstance(reason, str)
                or not reason.strip()
            ):
                raise PageResponseError(
                    "page_update_invalid", "unchanged requires only status, base_sha256 and reason"
                )
            return UnchangedPage(self.digest, reason)
        if status != "updated" or set(obj) - {
            "status",
            "base_sha256",
            "description",
            "type",
            "edits",
            "source_ranges",
        }:
            raise PageResponseError("page_update_invalid", "Use the declared block-edit fields")
        if self.source_ranges is not None:
            from ultrakb.agent.page_figures import validate_ranges

            validate_ranges(obj, self.source_ranges)
        for key in ("description", "type"):
            if key in obj and not isinstance(obj[key], str):
                raise PageResponseError("page_update_invalid", f"{key} must be a string")
        if "type" in obj and self.allowed_types is not None:
            # Published frontmatter uses title case; configuration uses lower case.
            # Echoing the captured value is not a page-wide metadata contribution.
            value = obj["type"].strip().lower()
            if value == self.request()["type"].strip().lower():
                obj.pop("type")
            elif value in self.allowed_types:
                obj["type"] = value
            else:
                raise PageResponseError(
                    "page_update_invalid",
                    f"type must belong to the allowed set: {sorted(self.allowed_types)}",
                )
        edits = obj.get("edits")
        metadata_changed = any(
            key in obj and obj[key] != self.request()[key] for key in ("description", "type")
        )
        if metadata_changed and not self.allow_metadata:
            raise PageResponseError(
                "page_update_invalid", "Metadata is outside this editing target"
            )
        if not isinstance(edits, list) or (not edits and not metadata_changed):
            raise PageResponseError("page_update_invalid", "A necessary update requires edits")
        by_block: dict[str, list[dict]] = {}
        for edit in edits:
            if not isinstance(edit, dict) or set(edit) - {"block_id", "operation", "content"}:
                raise PageResponseError("page_update_invalid", "Malformed block edit")
            identity, operation = edit.get("block_id"), edit.get("operation")
            if not isinstance(identity, str) or identity not in self.blocks:
                raise PageResponseError("page_update_invalid", "Choose an existing block_id")
            if self.allowed_blocks is not None and identity not in self.allowed_blocks:
                raise PageResponseError(
                    "page_update_invalid", "Target was not supplied for editing"
                )
            if not isinstance(operation, str) or operation not in {
                "replace",
                "insert_before",
                "insert_after",
                "delete",
            }:
                raise PageResponseError("page_update_invalid", "Unknown edit operation")
            if operation != "delete" and not isinstance(edit.get("content"), str):
                raise PageResponseError("page_update_invalid", "Edit content must be a string")
            if self.known_targets is not None and operation != "delete":
                from ultrakb.lint import strip_ghost_wikilinks

                edit = {
                    **edit,
                    "content": strip_ghost_wikilinks(edit["content"], self.known_targets)[0],
                }
            by_block.setdefault(identity, []).append(edit)
        from ultrakb.agent.page_assembly import assemble_blocks

        chunks, cursor = [], 0
        for identity, (start, end) in self.blocks.items():
            changes = by_block.get(identity, [])
            replacements = [e for e in changes if e["operation"] in {"replace", "delete"}]
            if len(replacements) > 1 or (
                any(e["operation"] == "delete" for e in changes) and len(changes) > 1
            ):
                raise PageResponseError(
                    "page_update_conflict", "Conflicting edits target one block"
                )
            chunks.append((self.body[cursor:start], False))
            chunks.extend(
                (e["content"], True) for e in changes if e["operation"] == "insert_before"
            )
            replacement = replacements[0] if replacements else None
            chunks.append(
                (
                    (
                        replacement.get("content", "")
                        if replacement["operation"] == "replace"
                        else ""
                    )
                    if replacement
                    else self.body[start:end],
                    replacement is not None,
                )
            )
            chunks.extend((e["content"], True) for e in changes if e["operation"] == "insert_after")
            cursor = end
        chunks.append((self.body[cursor:], False))
        newline = "\r\n" if "\r\n" in self.body else "\n"
        content = assemble_blocks(chunks, newline=newline)
        literals = _literal_blocks([text for text, _ in chunks])
        if literals != _literal_blocks([content]):
            content = assemble_blocks(chunks, newline=newline, separate=True)
        page = {
            "description": obj.get("description", self.request()["description"]),
            "content": content,
        }
        missing = [
            text
            for text in self.preserved_fragments
            if page["content"].count(text) < self.body.count(text)
        ]
        if missing:
            raise PageResponseError(
                "page_manual_content_removed",
                "Preserve the recorded manual additions verbatim: "
                + json.dumps(missing, ensure_ascii=False),
            )
        if literals != _literal_blocks([page["content"]]):
            raise PageResponseError(
                "page_assembly_invalid",
                "Page assembly changed a literal block; keep complete Markdown separators",
            )
        if self.source_ranges is not None:
            page["source_ranges"] = obj["source_ranges"]
        if "type" in obj:
            page["type"] = obj["type"]
        return parse_page(json.dumps(page, ensure_ascii=False))
