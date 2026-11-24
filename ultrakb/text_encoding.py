"""Recorded decoding of frozen text bytes with lenient fallback diagnostics."""

from __future__ import annotations

import codecs
import re

from ultrakb.compilation_report import active_validation_mode, report_diagnostic
from ultrakb.source_records import EncodingDecision, TextDecoding
from ultrakb.validation_policy import (
    DEFAULT_VALIDATION_MODE,
    DiagnosticItem,
    PipelineStage,
    ValidationMode,
    ValidationSeverity,
    parse_validation_mode,
)

XML_ENCODING_POLICY = "xml-signature-declaration-v1"
_LENIENT_FALLBACK_CODECS: tuple[str, ...] = ("utf-8", "gb18030", "latin-1")


def _xml_encoding(raw: bytes) -> EncodingDecision | None:
    if raw.startswith(
        (
            codecs.BOM_UTF8,
            codecs.BOM_UTF16_LE,
            codecs.BOM_UTF16_BE,
            codecs.BOM_UTF32_LE,
            codecs.BOM_UTF32_BE,
        )
    ):
        return None
    # XML 1.0 appendix F: opening bytes identify these byte orders before
    # interpreting the declaration. Preserve the actual byte order.
    for signature, name in (
        (b"\x00\x00\x00<", "utf-32-be"),
        (b"<\x00\x00\x00", "utf-32-le"),
        (b"\x00<\x00?", "utf-16-be"),
        (b"<\x00?\x00", "utf-16-le"),
    ):
        if raw.startswith(signature):
            return EncodingDecision(name=name, basis="signature", policy=XML_ENCODING_POLICY)
    if raw.startswith(b"<?xml"):
        end = raw.find(b"?>")
        declared = (
            re.search(rb"""\bencoding\s*=\s*["']([^"']+)["']""", raw[:end]) if end >= 0 else None
        )
        if declared:
            try:
                name = codecs.lookup(declared[1].decode("ascii")).name
            except (LookupError, UnicodeDecodeError) as exc:
                raise ValueError("XML declares an unsupported encoding") from exc
            return EncodingDecision(name=name, basis="declaration", policy=XML_ENCODING_POLICY)
    return None


class TextDecodingError(ValueError):
    def __init__(self, message: str, decision: EncodingDecision):
        super().__init__(message)
        self.decision = decision


def inspect_text_encoding(
    raw: bytes,
    *,
    source_format: str | None = None,
    policy: ValidationMode | str | None = None,
) -> TextDecoding:
    """Admission retains this before format parsing, including decoding failures."""
    diagnostics: tuple[str, ...]
    try:
        decision = _xml_encoding(raw) if source_format == "xml" else None
        if decision is not None:
            try:
                text = raw.decode(decision.name, errors="strict")
                if "\x00" in text:
                    raise ValueError("XML text contains NUL characters")
            except (ValueError, LookupError) as exc:
                raise TextDecodingError(str(exc), decision) from exc
            encoding, diagnostics = decision, ()
        else:
            text, encoding, diagnostics = decode_text(raw, policy=policy)
        if source_format == "xml":
            declared = re.match(
                r"""\ufeff?<\?xml\s+[^?]*?\bencoding\s*=\s*["']([^"']+)["']""", text
            )
            if declared:
                try:
                    name = codecs.lookup(declared[1]).name
                except LookupError as exc:
                    raise TextDecodingError(
                        "XML encoding declaration is unsupported", encoding
                    ) from exc
                actual = codecs.lookup(encoding.name).name
                compatible = name == actual or (
                    name in {"utf-16", "utf-32"} and actual in {name + "-le", name + "-be"}
                )
                if not compatible:
                    raise TextDecodingError(
                        "XML encoding declaration disagrees with its actual encoding", encoding
                    )
    except TextDecodingError as exc:
        return TextDecoding(encoding=exc.decision, diagnostics=(str(exc),), error=str(exc))
    except ValueError as exc:
        return TextDecoding(diagnostics=(str(exc),), error=str(exc))
    return TextDecoding(encoding=encoding, diagnostics=diagnostics, policy=encoding.policy)


def _lenient_fallback_decode(raw: bytes) -> tuple[str, EncodingDecision, tuple[str, ...]]:
    """Fallback decoder for lenient mode: lossless gb18030, then replace-mode codecs."""
    if b"\x00" in raw:
        raise TextDecodingError(
            "Text input contains NUL characters; refusing a binary input as text",
            EncodingDecision(name="utf-8", basis="detected"),
        )
    try:
        text = raw.decode("gb18030", errors="strict")
        if "\x00" not in text:
            decision = EncodingDecision(name="gb18030", basis="detected")
            msg = "非 UTF-8 文本已自动回退 gb18030 解码，请核对原文编码"
            report_diagnostic(
                DiagnosticItem(
                    code="text_encoding_fallback",
                    severity=ValidationSeverity.SOFT_WARNING,
                    stage=PipelineStage.PARSING.value,
                    message=msg,
                    repair_action="decoded_with_gb18030",
                )
            )
            return text, decision, (msg,)
    except UnicodeDecodeError:
        pass

    for codec in _LENIENT_FALLBACK_CODECS:
        try:
            text = raw.decode(codec, errors="replace")
        except LookupError:
            continue
        decision = EncodingDecision(name=codec, basis="detected")
        msg = f"非 UTF-8 文本无损解码失败，已使用 {codec} (errors='replace') 容错解码"
        report_diagnostic(
            DiagnosticItem(
                code="text_encoding_lossy_fallback",
                severity=ValidationSeverity.SOFT_WARNING,
                stage=PipelineStage.PARSING.value,
                message=msg,
                repair_action=f"decoded_with_{codec}_replace",
            )
        )
        return text, decision, (msg,)
    raise ValueError("Text encoding could not be determined")


def decode_text(
    raw: bytes,
    frozen: TextDecoding | None = None,
    *,
    policy: ValidationMode | str | None = None,
) -> tuple[str, EncodingDecision, tuple[str, ...]]:
    """Keep the BOM in decoded coordinates; normalization accounts for removing it."""
    mode = (
        parse_validation_mode(policy)
        if policy is not None
        else active_validation_mode(DEFAULT_VALIDATION_MODE)
    )
    diagnostics: tuple[str, ...] = ()
    if frozen:
        if frozen.error:
            raise ValueError(frozen.error)
        if frozen.encoding is None:
            raise ValueError("Frozen text decoding is missing its encoding")
        try:
            text = raw.decode(frozen.encoding.name, errors="strict")
        except UnicodeDecodeError:
            if mode is ValidationMode.STRICT:
                raise
            text = raw.decode(frozen.encoding.name, errors="replace")
        return (
            text,
            frozen.encoding,
            frozen.diagnostics,
        )
    for marker, name in (
        (codecs.BOM_UTF32_LE, "utf-32-le"),
        (codecs.BOM_UTF32_BE, "utf-32-be"),
        (codecs.BOM_UTF8, "utf-8"),
        (codecs.BOM_UTF16_LE, "utf-16-le"),
        (codecs.BOM_UTF16_BE, "utf-16-be"),
    ):
        if raw.startswith(marker):
            decision = EncodingDecision(name=name, basis="bom")
            try:
                text = raw.decode(name, errors="strict")
            except UnicodeDecodeError as exc:
                raise TextDecodingError(str(exc), decision) from exc
            break
    else:
        try:
            text = raw.decode("utf-8", errors="strict")
            decision = EncodingDecision(name="utf-8", basis="utf8")
        except UnicodeDecodeError:
            from charset_normalizer import from_bytes

            match = from_bytes(raw, threshold=0.1, enable_fallback=False).best()
            if match is None:
                if mode is ValidationMode.LENIENT:
                    return _lenient_fallback_decode(raw)
                raise ValueError(
                    "Text encoding could not be determined without data loss"
                ) from None
            try:
                text = raw.decode(match.encoding, errors="strict")
                roundtrip_ok = text.encode(match.encoding, errors="strict") == raw
            except (UnicodeDecodeError, UnicodeEncodeError, LookupError):
                roundtrip_ok = False
            if not roundtrip_ok:
                if mode is ValidationMode.LENIENT:
                    return _lenient_fallback_decode(raw)
                raise ValueError("Detected text encoding cannot reproduce the original bytes")
            decision = EncodingDecision(
                name=match.encoding,
                basis="detected",
                chaos=match.chaos,
                coherence=match.coherence,
            )
            diagnostics = (f"Encoding inferred as {match.encoding}; verify against the original.",)
    if "\x00" in text:
        raise TextDecodingError(
            "Text input contains NUL characters; refusing a binary input as text", decision
        )
    return text, decision, diagnostics
