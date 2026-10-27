"""Typed recognition text positions shared by readers, summaries and quotations."""

INTERPRETATION = (
    "native_text and ocr_transcription are attributable source transcriptions; OCR may have "
    "local gaps. visual_description is a generated observation of the referenced image, "
    "never an author quotation, original numeric value, table cell or procedure. Preserve "
    "its kind, image provenance and uncertainties when using it."
)


def page_text(evidence):
    text, spans = "", []
    for item in evidence:
        if text:
            text += "\n\n"
        start = len(text)
        if item.kind == "visual_description":
            text += "[Visual observation; generated, not original text]\n"
        text += item.text
        spans.append({"span": [start, len(text)], **item.model_dump(mode="json", exclude={"text"})})
    return text, spans


def native_pages(frozen, manifest_digest, doc_name):
    from ultrakb.source_contract import NATIVE_PAGE_POLICY

    pages = []
    for page in frozen.pages:
        evidence = [e for e in frozen.evidence if e.page == page.page]
        text, spans = page_text(evidence)
        images, references, roles = markdown_roles(text, spans, frozen.assets)
        for figure in (f for f in frozen.figures if f.page == page.page):
            path = f"images/{doc_name}/{figure.image.digest}.png"
            if text:
                text += "\n\n"
            start = len(text)
            text += path
            references.append([start, len(text)])
            roles.append({"role": "image", "span": references[-1]})
            images.append(
                {
                    "path": path,
                    "digest": figure.image.digest,
                    "caption": "",
                    "recognition": figure.model_dump(mode="json"),
                }
            )
        pages.append(
            {
                "page": page.page,
                "unit_kind": "page",
                "content": text,
                "image": f"images/{doc_name}/page-{page.page:04d}.png",
                "images": images,
                "source_structure_policy": NATIVE_PAGE_POLICY,
                "content_spans": roles,
                "image_reference_spans": references,
                "evidence_spans": spans,
                "recognition": {
                    "request_id": frozen.request_id,
                    "manifest_digest": manifest_digest,
                    "classification": frozen.classification,
                    "gate": frozen.gate,
                    "evidence": [e.model_dump(mode="json") for e in evidence],
                    "gaps": [g.model_dump(mode="json") for g in frozen.gaps if g.page == page.page],
                    "interpretation": INTERPRETATION,
                },
            }
        )
    return pages


def normalized_selection(raw, text):
    """Qualify the frozen normalization without reader labels or asset inventories."""
    from ultrakb.source_contract import qualify_pages
    from ultrakb.source_pages import read_page_selection

    selected = read_page_selection(raw)
    if not raw or any("recognition" not in page for page in raw):
        return None
    units, parts, segments = [], [], []
    cursor = 0
    for page in raw:
        end = max((item["span"][1] for item in page["evidence_spans"]), default=0)
        body = page["content"][:end]
        occurrences = [
            (span, image)
            for span, image in zip(page["image_reference_spans"], page["images"], strict=True)
            if span[1] <= end
        ]
        units.append(
            {
                **page,
                "content": body,
                "content_spans": [role for role in page["content_spans"] if role["span"][1] <= end],
                "image_reference_spans": [span for span, _ in occurrences],
                "images": [image for _, image in occurrences],
            }
        )
        if body:
            if parts:
                cursor += 2
            segments.append((cursor, cursor + len(body), page["page"]))
            parts.append(body)
            cursor += len(body)
    if "\n\n".join(parts) != text:
        raise ValueError("Recognition normalization differs from its fixed page evidence")
    return qualify_pages({**selected, "content": text, "units": units, "_page_segments": segments})


def selection_types(source):
    result = []
    for left, _, ordinal in source.get("_page_segments", []):
        page = next(unit for unit in source["units"] if unit["page"] == ordinal)
        stop = 0
        for item in page.get("evidence_spans", []):
            a, b = item["span"]
            if not 0 <= stop <= a < b <= len(page["content"]):
                raise ValueError("Recognition evidence positions disagree with native content")
            if item["kind"] not in {"native_text", "ocr_transcription", "visual_description"}:
                raise ValueError("Unknown recognition evidence kind")
            stop = b
            result.append({**item, "span": [left + a, left + b]})
    return result


def clip_types(source, start, end):
    return [
        {
            **item,
            "span": [max(a, start) - start, min(b, end) - start],
            "coverage": "complete" if start <= a and b <= end else "partial",
        }
        for item in source.get("_evidence_types", [])
        for a, b in [item["span"]]
        if a < end and b > start
    ]


def acceptance_source(source):
    """Verify the actual text domain without changing a historical request projection."""
    if isinstance(source, str) or "units" not in source:
        return source
    units = source["units"]
    recognized = [unit for unit in units if "recognition" in unit]
    if not recognized:
        return None if not units and source.get("unit_kind") == "page" else source
    if len(recognized) != len(units):
        return None
    import json

    from ultrakb.recognition.models import Evidence

    parts, normalized_types, originals = [], [], {}
    cursor, complete = 0, True
    for unit in units:
        try:
            evidence = [
                Evidence.model_validate_json(json.dumps(item))
                for item in unit["recognition"]["evidence"]
            ]
        except (ValueError, TypeError, KeyError):
            return None
        if any(item.page != unit["page"] for item in evidence):
            return None
        text, spans = page_text(evidence)
        coverage = [span for span in source.get("page_spans", []) if span["page"] == unit["page"]]
        complete = complete and (
            unit.get("text_coverage") == "complete"
            and len(coverage) == 1
            and coverage[0]["start"] == 0
            and coverage[0]["end"] >= len(text)
        )
        if text:
            if parts:
                cursor += 2
            normalized_types.extend(
                {**item, "span": [cursor + item["span"][0], cursor + item["span"][1]]}
                for item in spans
            )
            parts.append(text)
            cursor += len(text)
        for item in spans:
            key = item["evidence_id"]
            if key in originals:
                return None
            originals[key] = text, item
    if complete and "\n\n".join(parts) == source["content"]:
        return {**source, "evidence_types": normalized_types}
    # Reader windows retain page-relative ranges. Verify each supplied slice against
    # the fixed evidence, rather than searching for matching words in another region.
    supplied = source.get("evidence_types", [])
    for item in supplied:
        original = originals.get(item["evidence_id"])
        if original is None or item["kind"] != original[1]["kind"]:
            return None
        text, record = original
        a, b = record["span"]
        expected = [
            text[max(a, span["start"]) : min(b, span["end"])]
            for span in source.get("page_spans", [])
            if span["page"] == record["page"] and a < span["end"] and b > span["start"]
        ]
        left, right = item["span"]
        if len(expected) != 1 or source["content"][left:right] != expected[0]:
            return None
    return {**source, "evidence_types": supplied}


def author_range(source, start, end, *, typed=False):
    if isinstance(source, str):
        return True
    evidence = source.get("evidence_types", [])
    if typed and "evidence_types" in source:
        return any(
            item["kind"] in {"native_text", "ocr_transcription"}
            and item["span"][0] <= start < end <= item["span"][1]
            for item in evidence
        )
    return not any(
        e["kind"] == "visual_description" and e["span"][0] < end and e["span"][1] > start
        for e in evidence
    )


def markdown_roles(text, evidence_spans, assets):
    from pathlib import PurePosixPath

    from ultrakb.content_blocks import markdown_layout
    from ultrakb.markdown_images import image_references

    images, references, roles = [], [], []
    available = {a.digest for a in assets}
    for evidence in evidence_spans:
        if evidence["kind"] != "ocr_transcription" or evidence["text_format"] != "markdown":
            continue
        a, b = evidence["span"]
        body = text[a:b]
        tokens, offsets = markdown_layout(body)
        for token in tokens:
            if token.type == "table_open" and token.map:
                roles.append(
                    {
                        "role": "table",
                        "span": [a + offsets[token.map[0]], a + offsets[token.map[1]]],
                    }
                )
        for ref in image_references(body):
            path = ref.local_path
            if (
                not path
                or not path.startswith("recognition-assets/")
                or PurePosixPath(path).stem not in available
            ):
                continue
            span = [a + ref.start, a + ref.end]
            images.append(
                {
                    "path": path,
                    "content_reference": text[span[0] : span[1]],
                    "caption": "",
                    "digest": PurePosixPath(path).stem,
                    "recognition": {
                        "kind": "ocr_transcription",
                        "precision": "page",
                        "result_digest": evidence["result_digest"],
                    },
                }
            )
            references.append(span)
            roles.append({"role": "image", "span": span})
    roles.sort(key=lambda role: (role["span"][0], -role["span"][1]))
    return images, references, roles
