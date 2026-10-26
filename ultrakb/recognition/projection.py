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


def author_range(source, start, end):
    return isinstance(source, str) or not any(
        e["kind"] == "visual_description" and e["span"][0] < end and e["span"][1] > start
        for e in source.get("evidence_types", [])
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
