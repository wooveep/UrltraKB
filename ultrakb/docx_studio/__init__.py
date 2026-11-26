"""DOCX template management and KB-grounded Word document generation for Studio."""

from ultrakb.docx_studio.documents import list_documents, read_document_bytes, read_document_meta
from ultrakb.docx_studio.template_store import list_templates
from ultrakb.docx_studio.templates import (
    BUILTIN_TEMPLATE_ID,
    inspect_docx_template,
    render_docx_from_template,
    render_docx_preview_html,
)

__all__ = [
    "BUILTIN_TEMPLATE_ID",
    "inspect_docx_template",
    "list_documents",
    "list_templates",
    "read_document_bytes",
    "read_document_meta",
    "render_docx_from_template",
    "render_docx_preview_html",
]
