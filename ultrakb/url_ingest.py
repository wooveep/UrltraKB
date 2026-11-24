"""Fetch remote URLs into the knowledge base's ``raw/`` directory.

This module is the input-acquisition layer for ``ultrakb add <URL>``: it
takes an http(s) URL, decides whether it points at a PDF or an HTML
document (using both the HTTP ``Content-Type`` header and a magic-byte
sniff so a mistyped header doesn't fool us), saves a local file under
``raw/``, and hands the path back to the caller.

The caller (``ultrakb.cli.add``) then dispatches the saved path to the
normal local-file ingest pipeline (``add_single_file`` →
``convert_document`` → markitdown / PageIndex), so all the existing
short-vs-long-doc routing applies automatically based on the file
extension and page count.

PDF responses are streamed to disk in chunks (large papers can be tens
of MB). HTML responses are passed through trafilatura's main-content
extractor — saving the raw HTML directly would feed nav/footer/cookie
chrome into the LLM and produce noisy summaries.
"""

from __future__ import annotations

import logging
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import unquote, urlparse

import click

from ultrakb.compilation_report import report_diagnostic
from ultrakb.config import resolve_effective_config, resolve_validation_mode
from ultrakb.inputs import SUPPORTED_EXTENSIONS
from ultrakb.validation_policy import (
    DEFAULT_VALIDATION_MODE,
    DiagnosticItem,
    PipelineStage,
    ValidationMode,
    ValidationSeverity,
    parse_validation_mode,
)

logger = logging.getLogger(__name__)

_USER_AGENT = "ultrakb/url-fetcher (+https://github.com/wooveep/UrltraKB)"
_TIMEOUT_SECONDS = 30
_CHUNK_BYTES = 64 * 1024
_SNIFF_BYTES = 512
_HTML_MIN_EXTRACT_CHARS = 300
_MAX_FILENAME_STEM = 80
_RETRY_MAX_ATTEMPTS = 3
_RETRY_BASE_DELAY = 0.5

_MIME_EXTENSION_MAP: dict[str, str] = {
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/x-markdown": ".md",
    "text/csv": ".csv",
    "application/csv": ".csv",
    "application/xml": ".xml",
    "text/xml": ".xml",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/msword": ".doc",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/vnd.ms-powerpoint": ".ppt",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.ms-excel": ".xls",
}


def looks_like_url(s: str) -> bool:
    """Cheap check used by ``ultrakb add`` to branch into URL ingest."""
    return s.startswith(("http://", "https://"))


def _sniff_content_type(head: bytes, declared: str) -> str:
    """Return ``'pdf'``, ``'html'``, or ``'unknown'`` based on magic bytes,
    falling back to the server's declared Content-Type.

    Magic bytes win when they disagree with the header (some servers
    mislabel PDFs as ``application/octet-stream`` or send HTML
    interstitial pages with ``application/pdf``).
    """
    if head.startswith(b"%PDF-"):
        return "pdf"
    stripped = head.lstrip(b" \t\r\n\xef\xbb\xbf")  # strip BOM + leading whitespace
    if stripped[:1] == b"<":
        return "html"
    declared_main = declared.split(";")[0].strip().lower()
    if declared_main == "application/pdf":
        return "pdf"
    if declared_main.startswith("text/html") or declared_main == "application/xhtml+xml":
        return "html"
    return "unknown"


def _sanitize_filename(name: str, ext: str) -> str:
    """Make a filename safe for shell + filesystem use.

    - URL-decodes percent escapes.
    - Strips the existing extension **only when it matches the target
      ``ext``** — so ``"2509.11420"`` keeps its dot when we're saving a
      ``.pdf`` (the dot is part of the arxiv identifier, not an
      extension).
    - Replaces whitespace / parentheses / other non-``[a-zA-Z0-9._-]``
      chars with ``-``, collapses repeated ``-``, and trims.
    - Caps the stem at 80 chars to avoid filesystem limits.
    - Returns ``<stem><ext>``, falling back to ``document<ext>`` if the
      sanitized stem is empty.
    """
    decoded = unquote(name)
    if ext and decoded.lower().endswith(ext.lower()):
        stem = decoded[: -len(ext)]
    else:
        stem = decoded
    stem = re.sub(r"[^a-zA-Z0-9._-]+", "-", stem)
    stem = re.sub(r"-+", "-", stem).strip("-._")
    stem = stem[:_MAX_FILENAME_STEM].rstrip("-._")
    return f"{stem}{ext}" if stem else f"document{ext}"


def _parse_content_disposition_filename(header: str | None) -> str | None:
    """Extract a filename hint from a ``Content-Disposition`` header.

    Handles three forms (in priority order):

    1. ``filename*=UTF-8''percent-encoded`` (RFC 5987)
    2. ``filename="quoted with spaces.pdf"``
    3. ``filename=unquoted-no-spaces.pdf``
    """
    if not header:
        return None
    # RFC 5987 extended form first
    m = re.search(r"filename\*=(?:[\w-]+'[\w-]*')?([^;]+)", header)
    if m:
        return unquote(m.group(1).strip())
    # Quoted form (may contain spaces / parens / commas)
    m = re.search(r'filename="([^"]+)"', header)
    if m:
        return m.group(1)
    # Unquoted form (stops at whitespace or semicolon)
    m = re.search(r"filename=([^\s;]+)", header)
    if m:
        return m.group(1)
    return None


def _derived_filename(url: str, content_disposition: str | None, ext: str) -> str:
    """Derive a sanitized filename ending in ``ext`` from header or URL."""
    cd_name = _parse_content_disposition_filename(content_disposition)
    if cd_name:
        return _sanitize_filename(cd_name, ext)
    parsed = urlparse(url)
    last = (parsed.path.rsplit("/", 1)[-1] or parsed.netloc).strip()
    return _sanitize_filename(last or "document", ext)


def _pdf_filename(url: str, content_disposition: str | None) -> str:
    """Derive a ``.pdf`` filename for a downloaded PDF."""
    return _derived_filename(url, content_disposition, ".pdf")


def _detect_download_extension(
    declared: str,
    url: str,
    content_disposition: str | None,
) -> str | None:
    """Determine a supported local file extension for non-PDF/non-HTML URL responses."""
    cd_name = _parse_content_disposition_filename(content_disposition)
    for candidate in (cd_name, urlparse(url).path.rsplit("/", 1)[-1]):
        if not candidate:
            continue
        suffix = Path(unquote(candidate)).suffix.lower()
        if suffix in SUPPORTED_EXTENSIONS and suffix not in {".html", ".htm"}:
            return suffix
    declared_main = declared.split(";")[0].strip().lower()
    if declared_main in _MIME_EXTENSION_MAP:
        return _MIME_EXTENSION_MAP[declared_main]
    if declared_main.startswith("text/") and not declared_main.startswith("text/html"):
        return ".txt"
    return None


def _is_retryable_url_error(exc: Exception) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code == 429 or exc.code >= 500
    return isinstance(exc, (urllib.error.URLError, TimeoutError, OSError))


def _urlopen_with_retry(
    request: urllib.request.Request,
    *,
    timeout: float = _TIMEOUT_SECONDS,
    max_retries: int | None = None,
    base_delay: float | None = None,
    cancelled=None,
):
    """Open ``request`` with exponential backoff retries on transient network/timeout errors."""
    retries = _RETRY_MAX_ATTEMPTS if max_retries is None else max_retries
    delay_base = _RETRY_BASE_DELAY if base_delay is None else base_delay
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        _check_stop(cancelled)
        try:
            return urllib.request.urlopen(request, timeout=timeout)
        except Exception as exc:
            last_exc = exc
            if attempt >= retries or not _is_retryable_url_error(exc):
                raise
            delay = delay_base * (2**attempt)
            logger.warning(
                "URL fetch attempt %d/%d failed (%s); retrying in %.2fs",
                attempt + 1,
                retries + 1,
                exc,
                delay,
            )
            if delay > 0:
                time.sleep(delay)
    assert last_exc is not None
    raise last_exc


def _fallback_html_with_bs4(raw_html: str) -> tuple[str | None, str | None]:
    """Fallback HTML正文提取 when trafilatura yields empty content."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(raw_html, "html.parser")
    title = soup.title.string.strip() if soup.title and soup.title.string else None
    for tag in soup(["script", "style", "noscript", "iframe", "svg"]):
        tag.decompose()
    body = soup.body if soup.body is not None else soup
    text = ""
    try:
        from markdownify import markdownify

        text = markdownify(str(body), heading_style="ATX").strip()
    except Exception:
        text = ""
    if not text:
        text = body.get_text("\n", strip=True)
    return (text if text.strip() else None), title


def _unique_path(target: Path) -> Path:
    """Return ``target`` if it doesn't exist yet, otherwise append ``_2``,
    ``_3``, … to the stem until an unused name is found.

    Prevents silent overwrites in ``raw/`` when two different URLs
    sanitize to the same filename (e.g. two blog posts both titled
    "Introduction" → both ``Introduction.md``).
    """
    if not target.exists() and not target.is_symlink():
        return target
    stem = target.stem
    suffix = target.suffix
    parent = target.parent
    for i in range(2, 10_000):
        candidate = parent / f"{stem}_{i}{suffix}"
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
    raise RuntimeError(f"Could not find a free filename for {target} after 10k attempts")


def _download_stream_chunked(
    response,
    head_bytes: bytes,
    target: Path,
    *,
    cancelled=None,
    validation_mode: ValidationMode | str = DEFAULT_VALIDATION_MODE,
    on_quality=None,
    report=None,
) -> None:
    """Write ``head_bytes`` plus the remaining streamed body to ``target``."""
    mode = parse_validation_mode(validation_mode)
    received = len(head_bytes)
    with open(target, "wb") as fh:
        if head_bytes:
            fh.write(head_bytes)
        while True:
            _check_stop(cancelled)
            chunk = response.read(_CHUNK_BYTES)
            if not chunk:
                break
            fh.write(chunk)
            received += len(chunk)
    length = response.headers.get("Content-Length")
    if length is not None:
        try:
            expected = int(length)
        except (TypeError, ValueError):
            expected = None
        if expected is not None and received != expected:
            if mode is ValidationMode.STRICT:
                target.unlink(missing_ok=True)
                raise OSError("Transfer ended before its declared length was received")
            msg = (
                f"下载字节数（{received}）与 Content-Length（{expected}）不一致，"
                "宽松模式已保留文件并继续导入"
            )
            logger.warning("%s (%s)", msg, target.name)
            report_diagnostic(
                DiagnosticItem(
                    code="url_content_length_mismatch",
                    severity=ValidationSeverity.SOFT_WARNING,
                    stage=PipelineStage.ACQUIRING.value,
                    message=msg,
                    target_path=str(target),
                    recoverable=False,
                )
            )
            if on_quality:
                on_quality("content_length_mismatch")
            if report is not None:
                report(f"  [WARN] {msg}", err=True)


def _download_pdf_chunked(
    response,
    head_bytes: bytes,
    target: Path,
    *,
    cancelled=None,
    validation_mode: ValidationMode | str = DEFAULT_VALIDATION_MODE,
    on_quality=None,
    report=None,
) -> None:
    """Stream a PDF response to ``target``."""
    _download_stream_chunked(
        response,
        head_bytes,
        target,
        cancelled=cancelled,
        validation_mode=validation_mode,
        on_quality=on_quality,
        report=report,
    )


def _extract_html(
    url: str,
    raw_dir: Path,
    *,
    report=click.echo,
    cancelled=None,
    on_quality=None,
    announce_saved=True,
    validation_mode: ValidationMode | str = DEFAULT_VALIDATION_MODE,
) -> Path | None:
    """Fetch the URL through trafilatura (with BeautifulSoup fallback) and save ``.md``."""
    import trafilatura

    mode = parse_validation_mode(validation_mode)
    _check_stop(cancelled)
    raw_html = trafilatura.fetch_url(url)
    _check_stop(cancelled)
    if not raw_html:
        report(f"  [ERROR] Could not fetch URL: {url}", err=True)
        return None

    markdown = trafilatura.extract(
        raw_html,
        output_format="markdown",
        include_links=True,
    )
    bs4_title: str | None = None
    if not markdown and mode is ValidationMode.LENIENT:
        markdown, bs4_title = _fallback_html_with_bs4(raw_html)
        if markdown:
            report_diagnostic(
                DiagnosticItem(
                    code="url_html_bs4_fallback",
                    severity=ValidationSeverity.AUTO_REPAIRED,
                    stage=PipelineStage.ACQUIRING.value,
                    message="trafilatura 正文抽取为空，已自动回退 BeautifulSoup 正文提取",
                    target_path=url,
                    repair_action="beautifulsoup_fallback",
                    recoverable=False,
                )
            )
            if on_quality:
                on_quality("bs4_fallback")
    if not markdown:
        report(
            "  [ERROR] No main content extracted — page may be empty, JS-rendered, or paywalled.",
            err=True,
        )
        return None

    if len(markdown) < _HTML_MIN_EXTRACT_CHARS:
        if on_quality:
            on_quality("short_extraction")
        report(
            f"  [WARN] Only {len(markdown)} chars extracted — page may be "
            f"JS-rendered or behind a login. Saving anyway; inspect the "
            f"resulting wiki entry and use `ultrakb remove` if it's empty.",
            err=True,
        )

    metadata = trafilatura.extract_metadata(raw_html)
    title = (metadata.title if metadata else None) or bs4_title or url
    filename = _sanitize_filename(title, ".md")
    target = _unique_path(raw_dir / filename)
    target.write_text(markdown, encoding="utf-8")
    report(f"  Extracted: {title!r}")
    if announce_saved:
        report(f"  Saved: raw/{target.name} ({len(markdown) // 1024 or 1} KB clean markdown)")
    return target


def fetch_url_to_raw(
    url: str,
    kb_dir: Path,
    *,
    report=click.echo,
    cancelled=None,
    on_quality=None,
    announce_saved=True,
    validation_mode: ValidationMode | str | None = None,
) -> Path | None:
    """Fetch ``url`` into ``<kb>/raw/`` and return the local path."""
    _check_stop(cancelled)
    raw_dir = kb_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    if validation_mode is not None:
        mode = parse_validation_mode(validation_mode)
    else:
        try:
            mode = resolve_validation_mode(resolve_effective_config(kb_dir)[0])
        except Exception:
            mode = DEFAULT_VALIDATION_MODE

    report(f"Downloading: {url}")

    request = urllib.request.Request(
        url,
        headers={"User-Agent": _USER_AGENT, "Accept": "*/*"},
    )
    try:
        response = _urlopen_with_retry(request, timeout=_TIMEOUT_SECONDS, cancelled=cancelled)
    except urllib.error.HTTPError as exc:
        report(f"  [ERROR] HTTP {exc.code} {exc.reason}", err=True)
        return None
    except urllib.error.URLError as exc:
        report(f"  [ERROR] Network error: {exc.reason}", err=True)
        return None
    except Exception as exc:
        report(f"  [ERROR] Fetch failed: {exc}", err=True)
        return None

    with response:
        declared = response.headers.get("Content-Type", "") or ""
        content_disposition = response.headers.get("Content-Disposition")
        head_bytes = response.read(_SNIFF_BYTES)
        actual = _sniff_content_type(head_bytes, declared)
        final_url = response.geturl() or url

        if actual == "pdf":
            filename = _pdf_filename(final_url, content_disposition)
            target = _unique_path(raw_dir / filename)
            _download_pdf_chunked(
                response,
                head_bytes,
                target,
                cancelled=cancelled,
                validation_mode=mode,
                on_quality=on_quality,
                report=report,
            )
            size_mb = target.stat().st_size / (1024 * 1024)
            if announce_saved:
                report(f"  Saved: raw/{target.name} ({size_mb:.1f} MB PDF)")
            return target

        if actual != "html":
            ext = _detect_download_extension(declared, final_url, content_disposition)
            if ext is not None:
                filename = _derived_filename(final_url, content_disposition, ext)
                target = _unique_path(raw_dir / filename)
                _download_stream_chunked(
                    response,
                    head_bytes,
                    target,
                    cancelled=cancelled,
                    validation_mode=mode,
                    on_quality=on_quality,
                    report=report,
                )
                size_kb = target.stat().st_size // 1024 or 1
                if announce_saved:
                    report(f"  Saved: raw/{target.name} ({size_kb} KB {ext})")
                return target

    if actual == "html":
        return _extract_html(
            url,
            raw_dir,
            report=report,
            cancelled=cancelled,
            on_quality=on_quality,
            announce_saved=announce_saved,
            validation_mode=mode,
        )

    report(
        f"  [ERROR] Unsupported content type {declared!r} for URL ingest. "
        "Download the file manually and pass its path to `ultrakb add` instead.",
        err=True,
    )
    return None


def _check_stop(cancelled) -> None:
    if cancelled is not None and cancelled():
        from ultrakb.locks import LockCancelled

        raise LockCancelled("URL acquisition stopped")
