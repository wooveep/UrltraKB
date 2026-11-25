"""Source associations and content nature, independent of generated claims."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ultrakb import frontmatter

if TYPE_CHECKING:
    from ultrakb.application.query_views import QueryView

COMPILATION_FACT_RULES = """
Write source-grounded summaries, concepts, entities and updates. Organize descriptions
and bodies by subject, conditions and facts/procedures; evidence determines breadth.
Keep original names/titles unless sources give aliases; translations may accompany.
Navigation and generated pages locate originals, not verify claims. Match original
relations, units, revision, scope and strength (requirements, advice, permissions,
exclusions). Independent facts establish no causation, unchanged properties, guarantees
or defaults. Show premises and derivation for arithmetic/unit conversions; stay within
calculated bounds. Keep conflicting statements separate and distinguish synthesis
from recorded facts. Absence, exclusion and uniqueness need explicit originals or
complete verifiable scope enumeration. Window coverage proves reading, not subject
coverage; attach necessary reading limits to affected facts. Label external advice;
normally omit it from summaries. Reassess draft structure/assertions, including claimed
absences, against originals read. Keep new facts qualified. Preserve unrelated supported
facts, conditions, calculations and labelled synthesis: unread windows refute no old
facts. Changed sources retain their old basis and pending refresh status.
"""

ANSWER_SOURCE_RULES = """
Only original sources establish facts; summaries, concepts, entities and navigation only locate
them. Read originals for exact values, specs, API params, commands, prices, conditions and
inclusion/omission claims.
Lead directly with the core conclusion and key evidence, then expand details only as needed;
avoid verbosity and cover every required part of the question.
Bind each fact to its object, operation, condition, heading, revision and source location;
never fabricate guarantees, defaults, unchanged properties or negative rules. Keep conflicts
separate with sources and match source strength (requirement vs advice vs permission).
Read missing parts or follow continuation_action within budget; title matches, partial reads or
search misses never prove completeness or absence. Absence/uniqueness claims need explicit
source support or full verifiable enumeration.
Keep gaps local while retaining supported parts. Show inputs, units and derivation for
calculations/comparisons; label assumptions, separate facts from synthesis, and honor
document-only requests.
Images: call get_image when available for charts, diagrams, formulas or scans; otherwise treat
unread/failed images as unknown and state figure-only gaps. Historical figures are not evidence
for current pages; OCR/visual notes are not original text.
History: prior user turns show intent, not KB facts; prior assistant text is not evidence.
Never reconstruct omitted answers; ask to clarify unresolved references.
"""


def original_paths(view: QueryView, path: str, data: bytes | None = None) -> tuple[str, ...]:
    """Follow recorded summary/source associations using the bound reading snapshot."""
    from ultrakb.application.query_views import read_selected_file

    pending = [(path, data)]
    bound_units = None
    if view.scope.knowledge is not None:
        bound_units = {
            unit.unit_revision_id for unit in view.scope.knowledge.input_units(page=path)
        }
        if path in view.native_inputs:
            bound_units.add(view.native_inputs[path][0])
    seen: set[str] = set()
    originals = []
    while pending:
        name, content = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        if name not in view.files:
            continue
        if name.startswith("sources/") and name.endswith((".md", ".json")):
            if (
                bound_units is not None
                and name in view.native_inputs
                and view.native_inputs[name][0] not in bound_units
            ):
                continue
            originals.append(name)
            continue
        if not name.endswith(".md"):
            continue
        metadata = frontmatter.parse((content or read_selected_file(view, name)).decode("utf-8"))
        links = metadata.get("sources", [])
        if not isinstance(links, list) or any(not isinstance(link, str) for link in links):
            raise ValueError("Invalid generated-page source associations")
        if pointer := metadata.get("full_text"):
            if not isinstance(pointer, str):
                raise ValueError("Invalid summary original-source pointer")
            links = [pointer, *links]
        for link in links:
            paths = ()
            if view.scope.knowledge is not None:
                from ultrakb.application.storage_selection import page_source_paths

                paths = page_source_paths(view, path, link)
            pending.extend((path, None) for path in (paths or (link,)))
    return tuple(sorted(set(originals)))


def source_reference(view: QueryView, path: str) -> dict:
    from ultrakb.source_reading import native_source

    source = native_source(view, path)
    return {
        **source,
        "reader": source["reading_action"]["tool"],
        "source_revision_id": view.source_revisions_by_path.get(path),
        "knowledge_revision_id": view.knowledge_revision_id,
        "content_digest": view.files[path],
    }


def reading_metadata(view: QueryView, path: str, data: bytes | None = None) -> dict:
    directory = path.partition("/")[0]
    kind = {
        "sources": "original_source",
        "summaries": "derived_summary",
        "concepts": "derived_concept",
        "entities": "derived_entity",
    }.get(directory, "navigation" if path == "index.md" else "generated_content")
    return {
        "content_kind": kind,
        **_recognition_metadata(view, path, data),
        "original_sources": [
            source_reference(view, name) for name in original_paths(view, path, data)
        ],
        "interpretation": (
            "Source associations are not factual verification; read originals for document facts."
            if kind != "original_source"
            else "Original text and native locators; OCR and generated image explanations keep "
            "their recorded nature. Reading a subset does not establish absence elsewhere."
        ),
    }


def _recognition_metadata(view: QueryView, path: str, data: bytes | None) -> dict:
    """Use the same pinned page evidence to qualify a normalized Markdown alias."""
    if not path.endswith(".md") or path not in view.native_inputs:
        return {}
    unit, _ = view.native_inputs[path]
    body, native = view.source_paths_by_unit[unit]
    if path != body or not native.endswith(".json") or native.endswith(".content.json"):
        return {}
    import json

    from ultrakb.application.query_views import read_selected_file
    from ultrakb.recognition.projection import INTERPRETATION, normalized_selection

    raw = json.loads(read_selected_file(view, native))
    normalized = (data if data is not None else read_selected_file(view, path)).decode("utf-8")
    selected = normalized_selection(raw, normalized)
    if selected is None:
        return {}
    return {
        "evidence_types": selected["_evidence_types"],
        "evidence_interpretation": INTERPRETATION,
        "native_content_digest": view.files[native],
    }
