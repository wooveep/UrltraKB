"""Lossless OCR JSON capture: replace secrets/assets, preserve other numeric tokens."""

import base64
import binascii
import hashlib
import json
import re
from decimal import Decimal
from urllib.parse import urlsplit, urlunsplit

SECRET_FIELDS = frozenset(
    {
        "authorization",
        "apikey",
        "api_key",
        "access_token",
        "token",
        "secret",
        "api_token",
        "cookie",
        "set-cookie",
        "password",
    }
)


def json_locations(text):
    """Locate exact value tokens, including repeated keys and precise decimals."""
    decoder = json.JSONDecoder(parse_float=Decimal)
    locations = []

    def skip(index):
        while index < len(text) and text[index].isspace():
            index += 1
        return index

    def walk(index, path):
        index = skip(index)
        start = index
        if text[index] == "{":
            index = skip(index + 1)
            while text[index] != "}":
                key, index = decoder.raw_decode(text, index)
                if not isinstance(key, str):
                    raise ValueError("Invalid JSON object key")
                index = skip(index)
                if text[index] != ":":
                    raise ValueError("Invalid JSON object separator")
                index = skip(index + 1)
                value_start = index
                index = walk(index, (*path, key))
                if key.lower() in SECRET_FIELDS:
                    locations.append((value_start, index, (*path, key), None, True))
                index = skip(index)
                if text[index] == "}":
                    break
                if text[index] != ",":
                    raise ValueError("Invalid JSON object")
                index = skip(index + 1)
            return index + 1
        if text[index] == "[":
            index, ordinal = skip(index + 1), 0
            while text[index] != "]":
                index = skip(walk(index, (*path, ordinal)))
                ordinal += 1
                if text[index] == "]":
                    break
                if text[index] != ",":
                    raise ValueError("Invalid JSON array")
                index = skip(index + 1)
            return index + 1
        value, stop = decoder.raw_decode(text, index)
        if isinstance(value, str):
            locations.append((start, stop, path, value, False))
        return stop

    if skip(walk(0, ())) != len(text):
        raise ValueError("Trailing non-JSON capture data")
    return locations


def binary_image(value, max_bytes):
    encoded = value
    if value.startswith("data:"):
        header, separator, encoded = value.partition(",")
        if not separator or ";base64" not in header:
            return None
    elif not value.startswith(("iVBOR", "/9j/", "R0lGOD", "UklGR", "JVBERi0")):
        return None
    if len(encoded) > (max_bytes + 2) // 3 * 4:
        raise ValueError("Encoded OCR asset exceeds its captured limit")
    try:
        payload = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        return None
    media = next(
        (
            mime
            for magic, mime in (
                (b"\x89PNG\r\n\x1a\n", "image/png"),
                (b"\xff\xd8\xff", "image/jpeg"),
                (b"GIF8", "image/gif"),
                (b"RIFF", "image/webp"),
                (b"%PDF-", "application/pdf"),
            )
            if payload.startswith(magic)
        ),
        None,
    )
    return (payload, media) if media else None


def capture_json(raw, *, secrets=(), max_asset_bytes=16 * 1024 * 1024, external_assets=None):
    """Return a sanitized exact snapshot plus actual decoded assets and their field paths."""
    text = raw.decode("utf-8")
    locations = json_locations(text)
    redacted = [(a, b) for a, b, _, _, secret in locations if secret]
    replacements, assets = [], []
    external_assets = external_assets or {}
    for start, stop, path, value, secret in locations:
        if any(
            a <= start and stop <= b and (not secret or (a, b) != (start, stop))
            for a, b in redacted
        ):
            continue
        pointer = "/" + "/".join(str(p).replace("~", "~0").replace("/", "~1") for p in path)
        if secret:
            replacement = "[redacted]"
        elif value in external_assets:
            replacement = {"external_asset": external_assets[value], "field_path": pointer}
        elif decoded := binary_image(value, max_asset_bytes):
            payload, media = decoded
            identity = hashlib.sha256(payload).hexdigest()
            assets.append((pointer, payload, media))
            replacement = {
                "asset_digest": identity,
                "media_type": media,
                "byte_count": len(payload),
                "field_path": pointer,
            }
        elif value.startswith(("https://", "http://")) and any(
            (
                urlsplit(value).query,
                urlsplit(value).fragment,
                urlsplit(value).username,
                urlsplit(value).password,
            )
        ):
            parts = urlsplit(value)
            replacement = {
                "url_origin": urlunsplit((parts.scheme, parts.hostname or "", parts.path, "", "")),
                "url_digest": hashlib.sha256(value.encode()).hexdigest(),
                "asset_status": "not_fetched",
                "field_path": pointer,
            }
        else:
            replacement = value
            for token in secrets:
                if token:
                    replacement = replacement.replace(token, "[redacted]")
            replacement = re.sub(r"https?://[^\s<>\"')]+", _safe_inline_url, replacement)
            if replacement == value:
                continue
        replacements.append((start, stop, json.dumps(replacement, ensure_ascii=False)))
    for start, stop, replacement in sorted(replacements, reverse=True):
        text = text[:start] + replacement + text[stop:]
    return text.encode(), tuple(assets)


def _safe_inline_url(match):
    value = match.group()
    parts = urlsplit(value)
    if any((parts.query, parts.fragment, parts.username, parts.password)):
        return "[external URL sha256:" + hashlib.sha256(value.encode()).hexdigest() + "]"
    return value


def sanitize_text(value, *, secrets=()):
    for secret in secrets:
        if secret:
            value = value.replace(secret, "[redacted]")
    return re.sub(r"https?://[^\s<>\"')]+", _safe_inline_url, value)
