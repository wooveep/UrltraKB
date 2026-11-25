"""Pluggable layered document parsing package."""

from ultrakb.parsing.builtin_light import BuiltinLightParser
from ultrakb.parsing.cleaner import (
    CleaningStats,
    clean_markdown_text,
    clean_pages_markdown,
    clean_parsed_document,
)
from ultrakb.parsing.contracts import (
    DocumentParser,
    ExtractedAsset,
    LayoutMode,
    ParsedDocument,
    ParsedPage,
    ParseOptions,
    ParserCapabilities,
    ParserConfig,
    ParserProviderStatus,
    ProviderHealth,
)
from ultrakb.parsing.external_providers import (
    DoclingServeParser,
    MinerUApiParser,
    VlmOcrParser,
)
from ultrakb.parsing.image_ocr import annotate_document_images
from ultrakb.parsing.libreoffice_provider import (
    LocalLibreOfficeParser,
    detect_libreoffice_binary,
)
from ultrakb.parsing.local_engines import DoclingLocalParser, RapidOcrLocalParser
from ultrakb.parsing.mhtml_doc import is_mhtml_or_html_doc, parse_mhtml_or_html_doc
from ultrakb.parsing.registry import ParserRegistry, create_default_parser_registry
from ultrakb.parsing.spreadsheets import parse_spreadsheet

__all__ = [
    "BuiltinLightParser",
    "CleaningStats",
    "DoclingLocalParser",
    "DoclingServeParser",
    "DocumentParser",
    "ExtractedAsset",
    "LayoutMode",
    "LocalLibreOfficeParser",
    "MinerUApiParser",
    "ParseOptions",
    "ParsedDocument",
    "ParsedPage",
    "ParserCapabilities",
    "ParserConfig",
    "ParserProviderStatus",
    "ParserRegistry",
    "ProviderHealth",
    "RapidOcrLocalParser",
    "VlmOcrParser",
    "annotate_document_images",
    "clean_markdown_text",
    "clean_pages_markdown",
    "clean_parsed_document",
    "create_default_parser_registry",
    "detect_libreoffice_binary",
    "is_mhtml_or_html_doc",
    "parse_mhtml_or_html_doc",
    "parse_spreadsheet",
]
