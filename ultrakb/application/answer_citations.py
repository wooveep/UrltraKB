"""Bind answer links to captured source versions and actual returned originals."""

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt

from ultrakb.application.query_views import read_selected_file, resolve_read_path
from ultrakb.source_context import original_paths

_WIKI = re.compile(r"\[\[([^\]|]+)(?:\|[^\]]+)?\]\]")
_PAGE_LIST = r"\d{1,4}(?:\s*[,，、\-–—~]\s*\d{1,4})*"
_INLINE_PAGES = re.compile(
    rf"第\s*(?P<cn>{_PAGE_LIST})\s*页"
    rf"|(?<![\w/])(?:pages?\s+|pp?\.?\s*)(?P<en>{_PAGE_LIST})"
    r"(?!\w|\.\d|\s*[,，、\-–—~]\s*\d)",
    re.IGNORECASE,
)


def _page_numbers(spec):
    if not spec or len(spec) > 128 or not re.fullmatch(_PAGE_LIST, spec):
        return set()
    from pageindex.index.utils import parse_pages

    try:
        return set(parse_pages(spec.translate(str.maketrans("，、–—~", ",,---"))))
    except ValueError:
        return set()


def _page_mentions(markdown):
    mentions = {}
    for token in MarkdownIt("commonmark").enable("table").parse(markdown):
        for child in token.children or ():
            if child.type == "text":
                for match in _INLINE_PAGES.finditer(_WIKI.sub("", child.content)):
                    for page in sorted(_page_numbers(match["cn"] or match["en"])):
                        mentions.setdefault(page, match[0])
    return mentions


def _select_inline_citations(mentions, candidates):
    matches = {}
    for reference in candidates:
        if reference.get("kind") != "source" or not reference.get("returned"):
            continue
        source = reference.get("source_revision_id")
        unit = reference.get("unit_revision_id") or reference.get("unit_id")
        if not source or not unit:
            continue
        identity = (source, unit)
        covered = set()
        for location in reference.get("locations") or ():
            covered.update(_page_numbers(_pages_spec_from_locations([location])))
        for page in mentions.keys() & covered:
            matches.setdefault(page, {})[identity] = reference
    selected = {}
    for page, marker in mentions.items():
        sources = matches.get(page, {})
        if len(sources) != 1:
            continue
        identity, reference = next(iter(sources.items()))
        if identity not in selected:
            selected[identity] = {**reference, "target": marker, "locations": [{"pages": []}]}
        selected[identity]["locations"][0]["pages"].append(page)
    return list(selected.values())


def _doc_name(path):
    return Path(path).name.removesuffix(".content.json").removesuffix(".json").removesuffix(".md")


def citation_targets(markdown):
    values = []
    for token in MarkdownIt("commonmark").enable("table").parse(markdown):
        for child in token.children or ():
            if child.type == "text":
                values.extend(match[1] for match in _WIKI.finditer(child.content))
            elif child.type == "link_open":
                values.append(child.attrGet("href") or "")
    result = []
    for value in values:
        url = urlsplit(value)
        path = unquote(url.path)
        if url.scheme not in {"", "ultrakb"} or url.netloc or not path:
            continue
        path = path.removeprefix("./")
        if (
            Path(path).is_absolute()
            or "\\" in path
            or any(part in {"", ".", ".."} for part in path.split("/"))
        ):
            continue
        result.append((value, path))
    return tuple(dict.fromkeys(result))


def _source_identity(root, view, path):
    assert view.scope.knowledge is not None
    from ultrakb.storage.catalog_store import CatalogStore

    native = view.native_inputs.get(path)
    if native is None:
        return "reference", path, _doc_name(path), None, None
    unit = next(
        unit for unit in view.scope.knowledge.input_units() if unit.unit_revision_id == native[0]
    )
    source = CatalogStore(root, view.scope.knowledge.identity).revision(unit.source_revision_id)
    name = next(file.path for file in source.files if file.kind == "main")
    return "source", source.source_id, name, source.revision_id, unit.unit_id


def _stored_publication(view):
    bound = view.scope.knowledge
    if bound is None:
        return {}
    return {
        "storage_identity": {
            "kb_id": bound.identity.kb_id,
            "generation": bound.identity.generation,
        },
        "publication_id": bound.publication_id,
    }


def _same_input_read(view, read, path):
    if read.get("path") == path:
        return True
    target = view.native_inputs.get(path)
    observed = view.native_inputs.get(read.get("path"))
    return target is not None and observed is not None and target[0] == observed[0]


def capture_answer_citations(answer, selection, returned_reads):
    """Only the final Markdown selects citations; activity logs and focus are not inputs."""
    root, references = selection.kb_dir, []
    for target, candidate in citation_targets(answer):
        found = False
        for view in selection.views:
            try:
                page = resolve_read_path(view, candidate)
                paths = original_paths(view, page)
            except (OSError, ValueError):
                continue
            for path in paths:
                kind, identity, name, revision, unit = _source_identity(root, view, path)
                # Alias formats of one processing unit may name the same original.
                matches = [
                    read
                    for read in returned_reads
                    if read.get("digest") == view.files.get(read.get("path"))
                    and _same_input_read(view, read, path)
                ]
                if not page.startswith("sources/") and not matches:
                    continue
                base = view.native_file_roots.get(path, view.scope.wiki_dir)
                file = base / path
                read_selected_file(view, path)
                references.append(
                    {
                        "target": target,
                        "path": path,
                        "kind": kind,
                        "identity": identity,
                        "name": name,
                        "source_revision_id": revision,
                        "unit_id": unit,
                        "unit_revision_id": view.native_inputs[path][0]
                        if kind == "source"
                        else None,
                        "view_id": view.view_id,
                        "knowledge_revision_id": view.knowledge_revision_id,
                        "stored_path": str(file.relative_to(root)),
                        "stored_root": str(base.relative_to(root)),
                        "digest": view.files[path],
                        "returned": bool(matches),
                        "locations": [read.get("location", {}) for read in matches],
                        **_stored_publication(view),
                    }
                )
                found = True
            if not found and not page.startswith("sources/"):
                base = view.native_file_roots.get(page, view.scope.wiki_dir)
                references.append(
                    {
                        "target": target,
                        "path": page,
                        "kind": "reference",
                        "identity": page,
                        "name": page,
                        "returned": False,
                        "view_id": view.view_id,
                        "stored_path": str((base / page).relative_to(root)),
                        "stored_root": str(base.relative_to(root)),
                        "digest": view.files[page],
                        **_stored_publication(view),
                    }
                )
                found = True
        if not found:
            references.append(
                {
                    "target": target,
                    "path": candidate,
                    "kind": "reference",
                    "identity": candidate,
                    "name": candidate,
                    "returned": False,
                    "stored_path": None,
                    "digest": None,
                    "view_id": selection.views[0].view_id if selection.views else "legacy",
                }
            )
    mentions = _page_mentions(answer) if returned_reads else {}
    if mentions:
        for view in selection.views:
            by_path = {}
            for read in returned_reads:
                path = read.get("path")
                if (
                    not isinstance(path, str)
                    or path not in view.native_inputs
                    or read.get("digest") != view.files.get(path)
                    or not _page_numbers(_pages_spec_from_locations([read.get("location")]))
                ):
                    continue
                if path not in by_path:
                    kind, identity, name, revision, unit = _source_identity(root, view, path)
                    base = view.native_file_roots.get(path, view.scope.wiki_dir)
                    by_path[path] = {
                        "path": path,
                        "kind": kind,
                        "identity": identity,
                        "name": name,
                        "source_revision_id": revision,
                        "unit_id": unit,
                        "unit_revision_id": view.native_inputs[path][0],
                        "view_id": view.view_id,
                        "knowledge_revision_id": view.knowledge_revision_id,
                        "stored_path": str((base / path).relative_to(root)),
                        "stored_root": str(base.relative_to(root)),
                        "digest": view.files[path],
                        "returned": True,
                        "locations": [],
                        **_stored_publication(view),
                    }
                by_path[path]["locations"].append(read["location"])
            for reference in _select_inline_citations(mentions, by_path.values()):
                if any(
                    item.get("source_revision_id") == reference["source_revision_id"]
                    and item.get("unit_revision_id") == reference["unit_revision_id"]
                    and item["returned"]
                    for item in references
                ):
                    continue
                read_selected_file(view, reference["path"])
                references.append(reference)
    return {"version": 1, "references": references}


def validate_citation_snapshot(value):
    if value is None:
        return
    if (
        not isinstance(value, dict)
        or value.get("version") != 1
        or not isinstance(value.get("references"), list)
    ):
        raise ValueError("Invalid answer citation snapshot")
    for reference in value["references"]:
        if not isinstance(reference, dict) or any(
            not isinstance(reference.get(key), str)
            for key in ("target", "path", "kind", "identity", "name")
        ):
            raise ValueError("Invalid answer source reference")
        if (
            reference["kind"] not in {"source", "legacy", "reference"}
            or type(reference.get("returned")) is not bool
        ):
            raise ValueError("Invalid answer source provenance")


@dataclass(frozen=True)
class CitationGroup:
    kind: str
    identity: str
    name: str
    references: tuple[dict, ...]
    historical_unknown: bool = False


def answer_citations(answer):
    snapshot = answer.citations
    validate_citation_snapshot(snapshot)
    references = (
        retained_answer_references(answer.markdown, snapshot["references"])
        if snapshot
        else [
            {
                "target": target,
                "path": path,
                "kind": "reference",
                "identity": path.removesuffix(".md"),
                "name": path,
                "returned": False,
                "stored_path": None,
                "digest": None,
                "view_id": answer.view_id,
            }
            for target, path in citation_targets(answer.markdown)
        ]
    )
    groups = {}
    for reference in references:
        key = reference["kind"], reference["identity"]
        groups.setdefault(key, []).append(reference)
    return tuple(
        CitationGroup(kind, identity, values[0]["name"], tuple(values), snapshot is None)
        for (kind, identity), values in groups.items()
    )


def retained_answer_references(markdown, references):
    """Drop older tool-only citations while retaining unambiguous inline page evidence."""
    targets = {target for target, _ in citation_targets(markdown)}
    explicit = [reference for reference in references if reference["target"] in targets]
    inline = _select_inline_citations(
        _page_mentions(markdown),
        (reference for reference in references if reference["target"] not in targets),
    )
    return [*explicit, *inline]


def read_answer_reference(kb_dir: Path, reference, *, historical_unknown=False):
    root = kb_dir.resolve()
    if reference.get("storage_identity") is not None:
        from ultrakb.knowledge_scope import read_wiki_bytes

        scope = _answer_storage_scope(root, reference)
        data = read_wiki_bytes(scope, reference["path"])
        if hashlib.sha256(data).hexdigest() != reference["digest"]:
            raise ValueError("The bound answer source differs from its recorded digest")
        from .reading_assets import capture_reading_assets

        content, note, _ = _reference_content(data, root / "wiki" / reference["path"], reference)
        return content, note, capture_reading_assets(scope, reference["path"], content)
    if historical_unknown and reference.get("stored_path") is None:
        from ultrakb.application.pages import read_page
        from ultrakb.application.views import published_scope

        from .reading_assets import capture_reading_assets

        scope = published_scope(root, reference["view_id"])
        page = read_page(root, reference["path"].removesuffix(".md"), scope=scope)
        return (
            page.body,
            "该回答未保存证据快照；这是当前可读引用，无法确认生成时版本。",
            capture_reading_assets(scope, reference["path"], page.body),
        )
    raise ValueError("This reference lacks its retained main-store provenance")


def _answer_storage_scope(root, reference):
    from ultrakb.storage.database import DatabaseIdentity

    from .views import storage_scope

    try:
        identity = DatabaseIdentity(**reference["storage_identity"])
    except (TypeError, KeyError) as error:
        raise ValueError("Invalid answer storage identity") from error
    publication_id, view_id = reference.get("publication_id"), reference.get("view_id")
    if not isinstance(publication_id, str) or not isinstance(view_id, str):
        raise ValueError("A retained answer requires its exact publication identity")
    return storage_scope(root, identity, publication_id=publication_id, view_id=view_id)


def read_answer_reference_page(kb_dir: Path, reference, page: int):
    """Read the page and image locations from the cited immutable processing unit."""
    from ultrakb.knowledge_scope import reading_scope

    from .storage_sources import read_retained_input

    scope = _answer_storage_scope(kb_dir.resolve(), reference)
    with reading_scope(scope):
        view = scope.reading_view
        path = reference.get("path")
        native = view.native_inputs.get(path) if isinstance(path, str) else None
        if native is None or view.files[path] != reference.get("digest"):
            raise ValueError("The bound answer source differs from its recorded digest")
        unit_revision_id, _ = native
        source_id = reference.get("identity")
        if reference.get("unit_revision_id") not in (None, unit_revision_id):
            raise ValueError("The cited processing revision does not match the retained page")
        if reference.get("kind") != "source" or not isinstance(source_id, str):
            raise ValueError("This reference has no retained source pages")
        result = read_retained_input(
            scope.kb_dir,
            source_id,
            unit_revision_id,
            identity=scope.knowledge.identity,
            pages=str(page),
        )
        if result["source_revision_id"] != reference.get("source_revision_id"):
            raise ValueError("The cited source revision does not match the retained page")
        return {**result, "publication_id": scope.publication_id, "view_id": scope.view_id}


def _pages_spec_from_locations(locations) -> str | None:
    if not isinstance(locations, list):
        return None
    parts: list[str] = []
    for loc in locations:
        if not isinstance(loc, dict):
            continue
        pages = loc.get("pages")
        if isinstance(pages, str) and pages.strip():
            parts.append(pages.strip())
        elif isinstance(pages, list):
            nums = [str(p) for p in pages if isinstance(p, int) and p >= 1]
            if nums:
                parts.append(",".join(nums))
        elif isinstance(loc.get("page"), int) and loc["page"] >= 1:
            parts.append(str(loc["page"]))
    if not parts:
        return None
    return ",".join(dict.fromkeys(parts))


def _reference_content(data, path, reference):
    if path.name.endswith(".content.json"):
        from ultrakb.text_source import read_text_selection

        content = read_text_selection(json.loads(data))["content"]
    elif path.suffix == ".json":
        from ultrakb.source_pages import PageRangeError, read_page_selection

        raw_pages = json.loads(data)
        pages_spec = _pages_spec_from_locations(reference.get("locations"))
        if pages_spec:
            try:
                content = read_page_selection(raw_pages, pages_spec)["content"]
            except PageRangeError:
                content = read_page_selection(raw_pages)["content"]
        else:
            content = read_page_selection(raw_pages)["content"]
    else:
        content = data.decode("utf-8")
    note = "生成时原文版本；" + (
        "有本次原文读取记录（读取不表示覆盖全文或核实所有结论）。"
        if reference["returned"]
        else "仅为正文引用，未找到本次原文读取记录。"
    )
    if not reference["path"].startswith("sources/"):
        note = "生成时保留的摘要或知识页面；生成内容不能代替原文核实。"
    if reference.get("locations"):
        note += "\n本次返回的阅读位置：" + json.dumps(reference["locations"], ensure_ascii=False)
    return content, note, path.parent
