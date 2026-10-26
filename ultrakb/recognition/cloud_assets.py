"""Retain actual decoded resources and relocate OCR Markdown away from expiring URLs."""

import hashlib

from ultrakb.figure_assets import asset_path
from ultrakb.markdown_images import apply_image_edits, image_references

from .capture import binary_image


def retain_markdown_assets(text, images, fetch, *, limit):
    if not isinstance(images, dict):
        return text, (), False, False
    retained, mapping, failed = [], {}, set()
    for name, resource in list(images.items())[:64]:
        try:
            if not isinstance(name, str) or not isinstance(resource, str):
                raise ValueError("Invalid cloud image slot")
            decoded = binary_image(resource, limit)
            if decoded:
                payload, media = decoded
            elif resource.startswith(("http://", "https://")):
                payload = fetch(resource)
                media = (
                    "image/png" if payload.startswith(b"\x89PNG") else "application/octet-stream"
                )
            else:
                raise ValueError("Image slot was neither bytes nor a fetchable resource")
            if len(payload) > limit:
                raise ValueError("Cloud image exceeds its fixed limit")
            physical = asset_path(payload).rsplit("/", 1)[1]
            target = "recognition-assets/" + physical
            retained.append(("markdown/images/" + name, payload, media))
            mapping[name] = mapping[resource] = target
        except Exception:
            failed.add(name)
    edits, required_complete = [], True
    for ref in image_references(text):
        if ref.source in mapping:
            edits.append((ref.start, ref.end, ref.relocated(mapping[ref.source])))
        else:
            required_complete = False
            # A missing asset remains an explicit slot, never an expiring URL or invented image.
            edits.append(
                (
                    ref.start,
                    ref.end,
                    "[Missing OCR image sha256:"
                    + hashlib.sha256(ref.source.encode()).hexdigest()
                    + "]",
                )
            )
    return (
        apply_image_edits(text, edits),
        tuple(retained),
        not failed and len(images) <= 64,
        required_complete,
    )
