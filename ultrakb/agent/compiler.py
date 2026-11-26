"""Wiki compilation pipeline for UltraKB.

Pipeline leveraging LLM prompt caching:
  Step 1: Build base context A (schema + document content).
  Step 2: A → generate summary.
  Step 3: A + summary → concepts plan (create/update/related).
  Step 4: Concurrent LLM calls (A cached) → generate new + rewrite updated concepts.
  Step 5: Code adds cross-ref links to related concepts, updates index.

Anthropic prompt caching is enabled via ``cache_control`` markers at two
breakpoints: end of the document message (caches system + doc across all
N+M+2 calls) and end of the assistant summary message (caches the additional
summary prefix across N+M concept-generation calls). Providers that do not
support cache_control receive a normalized list-of-blocks content payload,
which LiteLLM passes through cleanly.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
import threading
import time
import unicodedata
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable, overload

import litellm

from ultrakb import frontmatter
from ultrakb.agent.compile_messages import build_page_messages as build_page_messages
from ultrakb.agent.page_delivery import validate_page_delivery as validate_page_delivery
from ultrakb.agent.page_updates import PageUpdate, UnchangedPage
from ultrakb.agent.summary_protocol import SHORT_SUMMARY_INSTRUCTIONS, summary_response_format
from ultrakb.compilation_report import report_compile_issue
from ultrakb.config import (
    DEFAULT_ENTITY_TYPES,
    resolve_entity_types,
)
from ultrakb.knowledge_scope import KnowledgeScope, resolve_scope
from ultrakb.lint import list_existing_wiki_targets, strip_ghost_wikilinks
from ultrakb.llm_execution import check_model_stop, raise_if_terminal
from ultrakb.locks import atomic_write_text
from ultrakb.schema import INDEX_SEED, get_agents_md
from ultrakb.source_context import COMPILATION_FACT_RULES
from ultrakb.source_refs import scan_affected_pages as scan_affected_pages

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Prompt templates
# ---------------------------------------------------------------------------

# DeepSeek/Qwen require the prompt itself to mention "json" when this kwarg
# is set; the templates below already do.
_JSON_RESPONSE_FORMAT = {"type": "json_object"}

_SYSTEM_TEMPLATE = (
    """\
You are UltraKB's wiki compilation agent for a personal knowledge base.

{schema_md}

Write all content in {language} language.
Use [[wikilinks]] to connect related pages (e.g. [[concepts/attention]]).
Only verified original figures may become executable Markdown images.
Image-like strings in TXT/CSV or examples are literal source data: preserve them
as inline code or escaped text, never promote them to a linked image.
"""
    + COMPILATION_FACT_RULES
)

_SUMMARY_USER = (
    """\
New document: {doc_name}

Full text:
{content}

Write a summary page for this document in Markdown.

"""
    + SHORT_SUMMARY_INSTRUCTIONS
)


# Default entity-type enum lives in the config layer (so config validation is
# centralized there and reusable by any command). ``_ENTITY_TYPE_LIST`` /
# ``_ENTITY_TYPES`` are the default name + validation set used when no
# config-driven set is threaded through; the EFFECTIVE set is resolved per-KB
# via ``resolve_entity_types(config)`` and substituted into the plan +
# entity-page prompts at call time inside ``_compile_concepts`` via the
# ``__ENTITY_TYPES__`` token.
_ENTITY_TYPE_LIST = DEFAULT_ENTITY_TYPES
_ENTITY_TYPES = frozenset(_ENTITY_TYPE_LIST)


_CONCEPTS_PLAN_USER = """\
Based on the summary above, decide how to update the wiki's CONCEPT pages and
ENTITY pages.

A CONCEPT is an abstract, recurring idea/pattern/mechanism (e.g. "agentic
systems"). An ENTITY is a specific named thing — a person, organization,
place, product, named work, or event (e.g. "Anthropic"). Each name goes in
exactly ONE group. A topic may have both (entity "NVIDIA" and concept
"ai-infrastructure-demand"); they cross-link, they do not merge.

Existing concept pages:
{concept_briefs}

Existing entity pages (with source counts = how many docs already cite them):
{entity_briefs}

Return a JSON object with two top-level keys, "concepts" and "entities".

"concepts" is an object with:
1. "create" — new concepts. Array of {{"name": "concept-slug", "title": "Title"}}
2. "update" — existing concepts with significant new info. Add a "brief" describing
   this source's proposed addition or revision and its key conditions, for example
   {{"name": "service-recovery", "title": "Service recovery",
     "brief": "Add the pre-recovery checks and the condition for using a spare copy"}}.
3. "related" — existing concept slugs to cross-link only. Array of strings.

"entities" is an object with the same three keys, but create/update objects
add a "type" field, one of: __ENTITY_TYPES__. Example:
   {{"name": "anthropic", "title": "Anthropic", "type": "organization"}}

Rules:
- For the first few documents, create 2-3 foundational concepts at most.
- Create an ENTITY page only when the entity is (a) central to this document
  or (b) likely to recur across sources. Do NOT page proper nouns mentioned
  only in passing. Aim for 3-6 high-value core entities per document at most;
  fewer for sparse documents.
- Use "update" for an existing page when this source contributes new or revised
  information, with that contribution in brief. The proposal will be checked against
  originals during generation; an inventory entry alone does not require editing.
  Use "related" when only navigation is needed; leave unrelated pages alone.
- Do NOT create concepts that are just the document topic itself.
- "related" is lightweight cross-linking only, no content rewrite.

Return ONLY valid JSON, no fences, no explanation.
"""

_KNOWN_TARGETS_USER = """\
The wiki currently contains these pages, and they are the COMPLETE list of \
valid [[wikilink]] targets you may use in the responses that follow:

{known_targets}

Rules for [[wikilinks]] in all subsequent responses:
- For [[concepts/X]]: X must appear in the whitelist above.
- For [[summaries/Y]]: Y must appear in the whitelist above.
- For [[entities/Z]]: Z must appear in the whitelist above.
- Do NOT invent new wikilink targets. If you want to mention a concept \
or entity that is not in the whitelist, write it as plain text without brackets.
"""

_CONCEPT_PAGE_USER = """\
Write the concept page for: {title}

This concept relates to the original document "{doc_name}" supplied above.
{update_instruction}

Return one JSON object containing these page fields and any required source_ranges:
- "description": A single sentence (under 100 chars) describing this topic as documented
- "source_ranges": When requested, the supplied range IDs used by the final body,
  in the same object as description and content
- "content": A reference page covering this topic's relevant original sections.
  Organize by operation or object: keep prerequisites and applicable variants with
  their steps, parameter values, exceptions and results. Include the conditions
  needed to use each operation, even when mentioned only once or on an adjacent
  page. Explain technical syntax and examples using normal Markdown; use explicit
  original excerpt references for exact quotations, retaining source conditions.
  Explain supported relationships and derivations with their premises. Keep sparse
  sources concise. Links provide navigation; the application appends source and
  related-page links. Use the whitelist for supported relationships in prose.

Return ONLY valid JSON, no fences.
"""

_CONCEPT_UPDATE_USER = """\
Update the concept page for: {title}

Integrate the new information from document "{doc_name}" using the temporary
editable blocks below. Preserve supported content and separate source conditions
outside the supplied original contexts. Correct demonstrably unsupported content
within the covered scope. Missing windows do not contradict old facts.
Proposed contribution (to assess against originals): {brief}
Return the updated or unchanged JSON described in the editable-block message;
navigation is assembled by code.
"""

_ENTITY_PAGE_USER = """\
Write the entity page for: {title}
The plan proposes type "{type}". Confirm the type using the original object's
description; use "other" when the original does not establish a supported type.

This entity relates to the original document "{doc_name}" supplied above.

Return one JSON object containing these page fields and any required source_ranges:
- "description": A single sentence (under 100 chars) identifying this entity
- "type": one of __ENTITY_TYPES__
- "source_ranges": When requested, the supplied range IDs used by the final body,
  in the same object as description, type and content
- "content": A Markdown page identifying the entity and reporting the relevant
  original statements and supported derivations. Keep a sparse source's page
  short. Related links establish no additional effects or guarantees. Omit
  external background and irrelevant unspecified rules. Preserve source-supported
  relationships in prose using the whitelist. The application appends navigation.

Return ONLY valid JSON, no fences.
"""

_ENTITY_UPDATE_USER = """\
Update the entity page for: {title}

Integrate new facts from document "{doc_name}" using the temporary editable
blocks below. The plan proposes type "{type}"; confirm it against original
object descriptions and use "other" when a supported type is not established.
Retain separate source conditions and unread material. Correct unsupported
content only within the supplied original scope. Return the block-edit JSON
described in the editable-block message, or explicit unchanged when no edit is needed.
Proposed contribution (to assess against originals): {brief}
Source-supported relationships remain prose and navigation
is assembled by code.
"""

# NOTE: the prompt templates intentionally KEEP the literal ``__ENTITY_TYPES__``
# token at import time. The effective entity-type list is resolved per-compile
# from config (see ``resolve_entity_types``) and substituted via ``str.replace``
# at call time inside ``_compile_concepts``. This lets ``entity_types:`` in
# ``.ultrakb/config.yaml`` override the default enum everywhere at once. The
# token is a plain string (not a ``{}`` placeholder) so it does not collide with
# the ``{{ }}`` JSON braces these templates feed to ``str.format``.


# ---------------------------------------------------------------------------
# LLM helpers
# ---------------------------------------------------------------------------


def _cached_text(text: str) -> list[dict]:
    """Wrap a text payload into a content-block list with an Anthropic
    ephemeral cache_control marker.

    LiteLLM passes the marker through to Anthropic (and OpenRouter →
    Anthropic). For other providers the marker is stripped at the request
    egress (see :func:`_strip_cache_control`, applied in :func:`_llm_call`),
    because not every provider merely *ignores* it — Gemini in particular
    turns it into a 400. The list-of-blocks payload that remains is a valid
    OpenAI-compatible content shape.
    """
    return [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]


def _accepts_cache_control(model: str) -> bool:
    """Whether ``model`` honours Anthropic-style ``cache_control`` markers.

    The markers emitted by :func:`_cached_text` are an Anthropic feature.
    LiteLLM forwards them to Anthropic directly, and to Anthropic (Claude)
    models served via OpenRouter, Bedrock and Vertex. For other providers —
    notably Gemini — LiteLLM instead translates the marker into a
    provider-native cached-content object that conflicts with
    ``system_instruction``/``tools`` and makes *every* request fail with
    ``400 CachedContent can not be used with ...``. Detect the provider so the
    marker can be dropped before it reaches such a backend.
    """
    # Import the real symbol rather than going through the module-level
    # ``litellm`` reference: provider detection must stay correct even when a
    # caller patches ``ultrakb.agent.compiler.litellm`` to stub out completion.
    from litellm import get_llm_provider

    try:
        provider = get_llm_provider(model)[1]
    except Exception:
        provider = ""
    lowered = model.lower()
    if provider == "anthropic":
        return True
    if provider in ("openrouter", "bedrock", "vertex_ai") and (
        "claude" in lowered or "anthropic" in lowered
    ):
        return True
    return False


def _strip_cache_control(messages: list[dict]) -> list[dict]:
    """Return ``messages`` with every ``cache_control`` key removed.

    Only list-of-blocks contents (see :func:`_cached_text`) can carry the
    marker; plain-string contents pass through untouched. The input is not
    mutated.
    """
    cleaned: list[dict] = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list):
            blocks = [
                {k: v for k, v in block.items() if k != "cache_control"}
                if isinstance(block, dict)
                else block
                for block in content
            ]
            msg = {**msg, "content": blocks}
        cleaned.append(msg)
    return cleaned


def _prepare_messages(model: str, messages: list[dict]) -> list[dict]:
    """Drop cache_control markers when ``model`` would reject them."""
    from ultrakb.agent.summary_protocol import prepare_summary_contract

    messages = prepare_summary_contract(messages)
    if _accepts_cache_control(model):
        return messages
    return _strip_cache_control(messages)


class _Spinner:
    """Animated dots spinner that runs in a background thread."""

    def __init__(self, label: str):
        self._label = label
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        sys.stdout.write(f"    {self._label}")
        sys.stdout.flush()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(timeout=1.0):
            sys.stdout.write(".")
            sys.stdout.flush()

    def stop(self, suffix: str = "") -> None:
        self._stop.set()
        if self._thread:
            self._thread.join()
        sys.stdout.write(f" {suffix}\n")
        sys.stdout.flush()


def _format_usage(elapsed: float, usage) -> str:
    """Format timing and token usage into a short summary string."""
    if usage is None:
        return f"{elapsed:.1f}s (usage unknown)"
    cached = getattr(usage, "prompt_tokens_details", None)
    cache_info = ""
    if cached and hasattr(cached, "cached_tokens") and cached.cached_tokens:
        cache_info = f", cached={cached.cached_tokens}"
    return f"{elapsed:.1f}s (in={usage.prompt_tokens}, out={usage.completion_tokens}{cache_info})"


def _fmt_messages(messages: list[dict], max_content: int = 200) -> str:
    """Format messages for debug output, truncating long content.

    Accepts both plain-string content and the list-of-blocks shape used by
    cache_control-tagged messages (joins all text blocks for preview).
    """
    parts = []
    for msg in messages:
        role = msg["role"]
        raw = msg["content"]
        if isinstance(raw, list):
            text = "".join(b.get("text", "") for b in raw if isinstance(b, dict))
        else:
            text = raw
        if len(text) > max_content:
            preview = text[:max_content] + f"... ({len(text)} chars)"
        else:
            preview = text
        parts.append(f"      [{role}] {preview}")
    return "\n".join(parts)


class TruncatedResponseError(Exception):
    """Raised when an LLM response hit the length cap and the caller asked to
    treat truncation as a failure (so a partial page is skipped, not written)."""


def _llm_call(
    model: str,
    messages: list[dict],
    step_name: str,
    raise_on_truncation: bool = False,
    *,
    bundle=None,
    prompt_version: str = "compiler-shared-v3",
    **kwargs,
) -> str:
    """Single LLM call with animated progress and debug logging."""
    from ultrakb.llm_execution import ModelRequest, compiler_executor

    executor = compiler_executor(model, bundle, kwargs)
    messages = _prepare_messages(executor.bindings.model("compile"), messages)
    request = ModelRequest(
        messages,
        operation="compile",
        stage=step_name,
        prompt_version=prompt_version,
        generation_options=kwargs,
    )
    spinner = _Spinner(step_name)
    spinner.start()
    t0 = time.time()
    suffix = ""

    try:
        result = executor.complete("compile", request)
        response = result.response
        content = response.choices[0].message.content or ""
        truncated = _warn_if_truncated(response, step_name, kwargs.get("max_tokens"))
        suffix = _format_usage(time.time() - t0, response.usage)
    finally:
        spinner.stop(suffix)
    logger.debug(
        "LLM response [%s]:\n%s", step_name, content[:500] + ("..." if len(content) > 500 else "")
    )
    if raise_on_truncation and truncated:
        raise TruncatedResponseError(
            f"LLM [{step_name}] hit the length limit; skipping to avoid a truncated page"
        )
    return content.strip()


async def _llm_call_async(
    model: str,
    messages: list[dict],
    step_name: str,
    raise_on_truncation: bool = False,
    *,
    bundle=None,
    prompt_version: str = "compiler-shared-v3",
    on_response=None,
    **kwargs,
) -> str:
    """Async LLM call with timing output and debug logging."""
    from ultrakb.llm_execution import ModelRequest, compiler_executor

    executor = compiler_executor(model, bundle, kwargs)
    messages = _prepare_messages(executor.bindings.model("compile"), messages)
    request = ModelRequest(
        messages,
        operation="compile",
        stage=step_name,
        prompt_version=prompt_version,
        generation_options=kwargs,
    )
    t0 = time.time()
    result = await executor.acomplete("compile", request, on_response=on_response)
    response = result.response
    content = response.choices[0].message.content or ""
    truncated = _warn_if_truncated(response, step_name, kwargs.get("max_tokens"))

    elapsed = time.time() - t0
    sys.stdout.write(f"    {step_name}... {_format_usage(elapsed, response.usage)}\n")
    sys.stdout.flush()
    logger.debug(
        "LLM response [%s]:\n%s", step_name, content[:500] + ("..." if len(content) > 500 else "")
    )
    if raise_on_truncation and truncated:
        raise TruncatedResponseError(
            f"LLM [{step_name}] hit the length limit; skipping to avoid a truncated page"
        )
    return content.strip()


def _summary_format(
    protocol,
    sections,
    model,
    bundle,
    checkpoints,
    requested=None,
    *,
    request_options=None,
    excerpt_ids=(),
):
    from ultrakb.llm_execution import active_executor

    executor = active_executor()
    credentials = executor.bindings.credentials() if executor else bundle
    model = executor.bindings.model("compile") if executor else model
    base_url = credentials.base_url if credentials else None
    if executor is None and request_options and "base_url" in request_options:
        base_url = request_options["base_url"]
    if checkpoints:
        checkpoints.prepare_summary_delivery()
    return summary_response_format(
        protocol,
        sections,
        model=model,
        base_url=base_url,
        requested=requested,
        excerpt_ids=excerpt_ids,
    )


@overload
async def _llm_call_page_async(
    model: str,
    messages: list[dict],
    step_name: str,
    *,
    page_update: PageUpdate,
    **kwargs,
) -> str | UnchangedPage: ...


@overload
async def _llm_call_page_async(
    model: str,
    messages: list[dict],
    step_name: str,
    *,
    page_update: None = None,
    **kwargs,
) -> str: ...


async def _llm_call_page_async(
    model: str,
    messages: list[dict],
    step_name: str,
    *,
    bundle=None,
    page_update: PageUpdate | None = None,
    read_current: Callable[[], str] | None = None,
    original_sources=None,
    initial_response: str | None = None,
    initial_error: TruncatedResponseError | None = None,
    response_protocol: str = "page-json",
    expected_sections: tuple[str, ...] = (),
    checkpoints=None,
    checkpoint_key: str = "",
    proposal_only: bool = False,
    figure_context=None,
    original_excerpts=None,
    create_delivery: tuple[str, ...] | None = None,
    link_registry=None,
    request_fits=None,
    max_attempts: int = 2,
    **kwargs,
) -> str | UnchangedPage:
    """Validate each page and repair only that response, at most once."""
    from ultrakb.agent.page_response import (
        PageResponseError,
        page_repair_message,
        parse_page,
    )

    if response_protocol not in {
        "page-json",
        "markdown",
        "summary-json",
        "summary-page-json",
        "summary-parts-json",
    }:
        raise ValueError("Unknown page response protocol")

    if original_excerpts is None and original_sources is not None:
        from ultrakb.agent.source_excerpts import SourceExcerpts

        original_excerpts = SourceExcerpts(original_sources)
    if original_excerpts is not None:
        from ultrakb.agent.compile_contract import request_version

        original_excerpts.request_version = request_version(checkpoints)
    if response_protocol == "summary-parts-json" and original_excerpts is None:
        raise ValueError("Structured summaries require original source windows")
    from ultrakb.agent.page_input import page_input

    messages = page_input(
        messages,
        figures=figure_context,
        excerpts=original_excerpts,
        structured=response_protocol == "summary-parts-json",
        compact=create_delivery is not None,
    )
    if response_protocol in {"summary-json", "summary-page-json", "summary-parts-json"}:
        kwargs["response_format"] = _summary_format(
            response_protocol,
            expected_sections,
            model,
            bundle,
            checkpoints,
            kwargs.get("response_format"),
            request_options=kwargs,
            excerpt_ids=tuple(original_excerpts.references)
            if original_excerpts and response_protocol == "summary-parts-json"
            else (),
        )

    correction = []
    repaired_links = None

    def observe_response(response):
        nonlocal received_raw
        received_raw = response.choices[0].message.content or ""
        if checkpoints:
            from ultrakb.compile_checkpoints import digest

            checkpoints.record_received_response(
                checkpoint_key,
                digest(messages),
                received_raw,
                stage=step_name,
                response_protocol=response_protocol,
                expected_sections=expected_sections,
                code="page_truncated_response"
                if response.choices[0].finish_reason == "length"
                else "response_received",
                attempt=attempt + 1,
                response_format=kwargs.get("response_format"),
            )
        if (
            attempt
            and checkpoints
            and getattr(response.choices[0], "finish_reason", None) == "length"
        ):
            from ultrakb.compile_checkpoints import digest

            checkpoints.record_failure(checkpoint_key, digest(messages), "page_truncated_response")

    attempt = 0
    attempt_limit = max(1, max_attempts)
    while attempt < attempt_limit:
        raw = received_raw = None
        try:
            if attempt == 0 and initial_error is not None:
                raise initial_error
            raw = (
                repaired_links
                if repaired_links is not None
                else initial_response
                if attempt == 0 and initial_response is not None
                else await _llm_call_async(
                    model,
                    messages + correction,
                    step_name,
                    raise_on_truncation=True,
                    bundle=bundle,
                    on_response=observe_response,
                    **kwargs,
                )
            )
            from ultrakb.execution_timing import phase_observation

            with phase_observation("validation", stage=step_name, work_id=checkpoint_key):
                if link_registry:
                    if response_protocol == "page-json" and page_update is None:
                        # Syntax recovery must precede identity validation, including
                        # its bounded repair. Every later validator sees this object.
                        raw = json.dumps(parse_page(raw), ensure_ascii=False)
                    raw = link_registry.response(raw)
                result = validate_page_delivery(
                    raw,
                    response_protocol=response_protocol,
                    expected_sections=expected_sections,
                    original_excerpts=original_excerpts,
                    page_update=page_update,
                    read_current=read_current,
                    proposal_only=proposal_only,
                    figure_context=figure_context,
                    expected_coverage=create_delivery or (),
                )
            if attempt:
                report_compile_issue("page_response_repaired")
            if checkpoints and original_excerpts and original_excerpts.resolutions:
                recorder = getattr(checkpoints, "record_delivery_resolution", None)
                if recorder:
                    from ultrakb.compile_checkpoints import digest

                    recorder(
                        checkpoint_key,
                        digest(messages),
                        raw,
                        str(result),
                        original_excerpts.resolutions,
                    )
            # Keep reference IDs in accepted checkpoints, so identical original
            # occurrences still have a precise selection after a restart. The
            # summary assembler renders this validated protocol deterministically.
            return raw if response_protocol == "summary-parts-json" else result
        except (PageResponseError, TruncatedResponseError) as error:
            code = getattr(error, "code", "page_truncated_response")
            if code == "page_update_stale":
                raise
            diagnostic = None
            failed_response = received_raw if received_raw is not None else raw
            if checkpoints and failed_response is not None:
                from ultrakb.compile_checkpoints import digest

                diagnostic = checkpoints.record_invalid_response(
                    checkpoint_key,
                    digest(messages),
                    failed_response,
                    stage=step_name,
                    response_protocol=response_protocol,
                    expected_sections=expected_sections,
                    code=code,
                    detail=str(error),
                    attempt=attempt + 1,
                    field_errors=getattr(error, "field_errors", ()),
                    response_format=kwargs.get("response_format"),
                )
            if (
                code in {"page_link_ambiguous", "page_link_unresolved"}
                and link_registry
                and request_fits
            ):
                from ultrakb.agent.link_resolution import resolve_response_links

                repaired_links = await resolve_response_links(
                    failed_response,
                    link_registry,
                    error.field_errors,
                    model=model,
                    bundle=bundle,
                    call=_llm_call_async,
                    fits=request_fits,
                    checkpoints=checkpoints,
                    key=checkpoint_key,
                    stage=step_name,
                    options=kwargs,
                )
                continue
            if attempt + 1 >= attempt_limit:
                if checkpoints:
                    from ultrakb.compile_checkpoints import digest

                    checkpoints.record_failure(checkpoint_key, digest(messages), code)
                report_compile_issue(code)
                detail = f"{step_name}: {error}"
                if diagnostic:
                    detail += f"; failed response: {diagnostic}"
                raise PageResponseError(
                    code, detail, field_errors=getattr(error, "field_errors", ())
                ) from error
            if checkpoints:
                from ultrakb.compile_checkpoints import digest

                try:
                    checkpoints.claim_repair(checkpoint_key, digest(messages))
                except PageResponseError as repair_error:
                    checkpoints.record_failure(checkpoint_key, digest(messages), code)
                    report_compile_issue(code)
                    if diagnostic:
                        raise PageResponseError(
                            repair_error.code,
                            f"{repair_error}; {step_name}: {error}; failed response: {diagnostic}",
                            field_errors=getattr(error, "field_errors", ()),
                        ) from repair_error
                    raise
            from ultrakb.compilation_report import report_compile_repair

            report_compile_repair()
            if create_delivery is not None:
                from ultrakb.agent.create_delivery import create_repair_message

                correction = [create_repair_message(code, create_delivery)]
                repaired_links = None
                attempt += 1
                continue
            correction = [
                page_repair_message(
                    code,
                    f"{step_name}: {error}",
                    page_update=page_update is not None,
                    response_protocol=response_protocol,
                    expected_sections=expected_sections,
                    field_errors=getattr(error, "field_errors", ()),
                )
            ]
            repaired_links = None
            attempt += 1
    raise AssertionError("Unreachable page retry state")


async def _generate_pages(coroutines):
    """Keep ordinary page failures partial; stop siblings for terminal failures."""

    async def generate(coroutine):
        try:
            return await coroutine
        except BaseException as error:
            raise_if_terminal(error)
            if not isinstance(error, Exception):
                raise
            return error

    tasks = [asyncio.create_task(generate(coroutine)) for coroutine in coroutines]
    try:
        return await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


async def _close_async_llm_clients() -> None:
    """Close LiteLLM's cached async (aiohttp) clients for the current loop.

    LiteLLM caches its async clients per event loop. ``add_single_file`` runs
    each doc in its own ``asyncio.run`` loop, so without this the clients are
    orphaned when the loop is torn down and their connections pile up in
    CLOSE-WAIT, leaking sockets/FDs across a long ingest. Call this from a
    ``finally`` inside the compile coroutines so the clients are closed in the
    same loop that created them. Best-effort: never raises, so cleanup can't
    mask a real compilation error or break ingest.
    """
    from ultrakb.llm_execution import active_executor

    if active_executor() is not None:
        return  # A task must not close clients belonging to another concurrent task.
    try:
        await litellm.close_litellm_async_clients()
    except Exception:
        logger.debug("litellm async client cleanup failed", exc_info=True)


def _warn_if_truncated(response, step_name: str, max_tokens: int | None) -> bool:
    """Warn when the LLM hit the max_tokens cap; return True if it did.

    ``json_repair`` will silently salvage the truncated prefix, so without
    this the caller can't tell a short response from a cut-off one. Callers
    that write a page from the response can pass ``raise_on_truncation=True``
    to ``_llm_call``/`_llm_call_async`` to turn a truncated response into a
    skip instead of persisting partial content.
    """
    try:
        finish_reason = response.choices[0].finish_reason
    except (AttributeError, IndexError):
        return False
    if finish_reason != "length":
        return False
    cap = f" (max_tokens={max_tokens})" if max_tokens else ""
    logger.warning("LLM [%s] hit length limit%s — output may be truncated.", step_name, cap)
    sys.stdout.write(f"    [WARN] {step_name} hit length limit{cap} — output may be truncated.\n")
    sys.stdout.flush()
    return True


def _parse_json(text: str) -> list | dict:
    """Parse JSON from LLM response, handling fences, prose, and malformed JSON."""
    from json_repair import repair_json

    cleaned = text.strip()
    if cleaned.startswith("```"):
        first_nl = cleaned.find("\n")
        cleaned = cleaned[first_nl + 1 :] if first_nl != -1 else cleaned[3:]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
    result = json.loads(repair_json(cleaned.strip()))
    if not isinstance(result, (dict, list)):
        raise ValueError(f"Expected JSON object or array, got {type(result).__name__}")
    return result


def _parse_page_json(text: str) -> dict:
    from ultrakb.agent.page_response import parse_page

    return parse_page(text)


def _page_fields(raw: str) -> tuple[str, str, dict | None]:
    from ultrakb.agent.page_response import page_fields

    return page_fields(raw)


def _filter_concept_items(items: list, label: str) -> list[dict]:
    """Keep only dicts that carry a non-empty ``name``; warn about anything else."""
    if not isinstance(items, list):
        report_compile_issue("malformed_plan_items", "concepts", "entities")
        logger.warning(
            "concepts plan: %s was %s, expected list — dropping", label, type(items).__name__
        )
        return []
    valid = [
        c
        for c in items
        if isinstance(c, dict) and isinstance(c.get("name"), str) and c["name"].strip()
    ]
    if len(valid) < len(items):
        reasons: list[str] = []
        for c in items:
            if not isinstance(c, dict):
                reasons.append(type(c).__name__)
            elif not isinstance(c.get("name"), str) or not c["name"].strip():
                reasons.append("dict-missing-name")
        logger.warning(
            "concepts plan: dropped %d malformed %s item(s) (reasons: %s)",
            len(items) - len(valid),
            label,
            ", ".join(sorted(set(reasons))),
        )
    return valid


def _require_nonempty_content(content, name: str, kind: str = "concept") -> None:
    """Raise if a concept body is missing or whitespace-only."""
    if not isinstance(content, str) or not content.strip():
        raise ValueError(f"LLM returned empty content for {kind} {name!r}")


def _filter_related_slugs(items: list) -> list[str]:
    """Keep only non-empty string slugs; warn about anything else."""
    if not isinstance(items, list):
        report_compile_issue("malformed_plan_items", "concepts", "entities")
        logger.warning(
            "concepts plan: related was %s, expected list — dropping", type(items).__name__
        )
        return []
    valid = [s for s in items if isinstance(s, str) and s.strip()]
    if len(valid) < len(items):
        bad_types = sorted(
            {type(s).__name__ for s in items if not (isinstance(s, str) and s.strip())}
        )
        logger.warning(
            "concepts plan: dropped %d malformed related item(s) (types: %s)",
            len(items) - len(valid),
            ", ".join(bad_types),
        )
    return valid


def _filter_entity_items(items: object, valid_types: frozenset | None = None) -> list[dict]:
    """Validate entity create/update objects: require name+title, coerce type.

    Each kept item is normalized to ``{"name", "title", "type"}`` where
    ``type`` falls back to ``"other"`` when missing or outside ``valid_types``
    and ``title`` falls back to ``name``. ``valid_types`` defaults to the
    module-level ``_ENTITY_TYPES`` so callers that don't thread a config-driven
    set keep today's behavior.
    """
    if valid_types is None:
        valid_types = _ENTITY_TYPES
    out: list[dict] = []
    if not isinstance(items, list):
        report_compile_issue("malformed_plan_items", "concepts", "entities")
        return out
    for it in items:
        if not isinstance(it, dict):
            continue
        name = it.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        title = it.get("title") if isinstance(it.get("title"), str) else name
        etype = it.get("type")
        if not isinstance(etype, str) or etype not in valid_types:
            etype = "other"
        out.append({"name": name, "title": title, "type": etype})
    return out


def _parse_entities_plan(parsed: object, valid_types: frozenset | None = None) -> dict:
    """Extract the entities group from a plan dict, with graceful fallback.

    Returns ``{"create": [...], "update": [...], "related": [...]}``. A
    missing/malformed ``entities`` key yields empty lists, so older or
    partial LLM responses never raise.
    """
    empty = {"create": [], "update": [], "related": []}
    if not isinstance(parsed, dict):
        return empty
    group = parsed.get("entities")
    if not isinstance(group, dict):
        if "entities" in parsed:
            report_compile_issue("malformed_plan_items", "concepts", "entities")
        return empty
    return {
        "create": _filter_entity_items(group.get("create", []), valid_types),
        "update": _filter_entity_items(group.get("update", []), valid_types),
        "related": _filter_related_slugs(group.get("related", [])),
    }


# ---------------------------------------------------------------------------
# File I/O helpers
# ---------------------------------------------------------------------------


def _read_wiki_context(wiki_dir: Path) -> tuple[str, list[str]]:
    """Read current index.md content and list of existing concept slugs."""
    index_path = wiki_dir / "index.md"
    index_content = index_path.read_text(encoding="utf-8") if index_path.exists() else ""

    concepts_dir = wiki_dir / "concepts"
    existing = sorted(p.stem for p in concepts_dir.glob("*.md")) if concepts_dir.exists() else []

    return index_content, existing


def _resolve_description(fm: dict) -> str:
    """Return a non-empty description string from a frontmatter dict.

    Checks ``description`` first, then the legacy ``brief`` key. Returns
    an empty string when neither key holds a non-blank string value.
    """
    for key in ("description", "brief"):
        v = fm.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _read_concept_briefs(wiki_dir: Path) -> str:
    """Read existing concept pages and return compact one-line summaries.

    For each concept, reads the ``description:`` field (falling back to legacy
    ``brief:``) from YAML frontmatter if present; otherwise falls back to
    truncating the first 150 chars of the body (newlines collapsed to spaces).
    Formats each as ``- {slug}: {description}``.

    Returns "(none yet)" if the concepts directory is missing or empty.
    """
    concepts_dir = wiki_dir / "concepts"
    if not concepts_dir.exists():
        return "(none yet)"

    md_files = sorted(concepts_dir.glob("*.md"))
    if not md_files:
        return "(none yet)"

    lines: list[str] = []
    for path in md_files:
        text = path.read_text(encoding="utf-8")
        fm_dict = frontmatter.parse(text)
        brief = _resolve_description(fm_dict)
        if not brief:
            parts = frontmatter.split(text)
            body = parts[1] if parts is not None else text
            brief = body.strip().replace("\n", " ")[:150]
        if brief:
            lines.append(f"- {path.stem}: {brief}")

    return "\n".join(lines) or "(none yet)"


def _read_entity_briefs(wiki_dir: Path) -> str:
    """Read existing entity pages as compact lines for the plan call.

    Formats each as ``- {slug} ({type}, {n} sources) — {brief}``. The source
    count is the cross-document recurrence signal the LLM uses to decide
    create-vs-update and salience. Returns "(none yet)" when empty.
    """
    entities_dir = wiki_dir / "entities"
    if not entities_dir.exists():
        return "(none yet)"

    md_files = sorted(entities_dir.glob("*.md"))
    if not md_files:
        return "(none yet)"

    lines: list[str] = []
    for path in md_files:
        text = path.read_text(encoding="utf-8")
        fm_dict = frontmatter.parse(text)
        brief = _resolve_description(fm_dict)
        etype = str(fm_dict.get("type") or "").strip().lower() or "other"
        n_sources = len(fm_dict["sources"]) if isinstance(fm_dict.get("sources"), list) else 0
        if not brief:
            parts = frontmatter.split(text)
            body = parts[1] if parts is not None else text
            brief = body.strip().replace("\n", " ")[:150]
        suffix = f" — {brief}" if brief else ""
        lines.append(f"- {path.stem} ({etype}, {n_sources} sources){suffix}")

    return "\n".join(lines) or "(none yet)"


def _iter_h2_headings(lines: list[str]) -> list[tuple[int, str]]:
    """Return ``[(line_index, normalized_heading), ...]`` for every ATX H2.

    A line counts as H2 when it starts with ``"## "`` (two hashes + space).
    ``normalized_heading`` is the line with trailing whitespace stripped, so
    ``"## Documents "`` normalizes to ``"## Documents"`` — letting callers
    use exact-string comparison without tripping on stray whitespace.

    Used by ``_get_section_bounds`` so heading lookup and the next-section
    boundary share one scan and one normalization rule.
    """
    return [(i, line.rstrip()) for i, line in enumerate(lines) if line.startswith("## ")]


def _get_section_bounds(lines: list[str], heading: str) -> tuple[int, int] | None:
    """Return the [start, end) bounds for a Markdown H2 section.

    Uses ``_iter_h2_headings`` so the same H2 detection that finds the
    target heading also determines the section's end (the next H2). A
    drifted ``"## Documents "`` matches ``"## Documents"`` because both
    sides are normalized.
    """
    headings = _iter_h2_headings(lines)
    for k, (idx, normalized) in enumerate(headings):
        if normalized == heading:
            start = idx + 1
            end = headings[k + 1][0] if k + 1 < len(headings) else len(lines)
            return start, end
    return None


def _ensure_h2_section(lines: list[str], heading: str, *, quiet: bool = False) -> None:
    """Ensure an H2 section ``heading`` exists in ``lines``; append if missing.

    Recovers from hand-edited or drifted index.md files where the expected
    section was removed or renamed — without this, downstream inserts would
    silently no-op and entries would be dropped.

    ``quiet=True`` suppresses the drift warning. Use it when adding a section
    is the normal, expected operation (e.g. a backlink helper creating a
    ``## Related Documents`` / ``## Entities`` section on a page for the first
    time), as opposed to repairing a drifted index.
    """
    if _get_section_bounds(lines, heading) is not None:
        return
    if not quiet:
        logger.warning(
            "Wiki page is missing %r section; appending it. "
            "Check whether the file was hand-edited away from the canonical layout.",
            heading,
        )
    while lines and lines[-1] == "":
        lines.pop()
    if lines:
        lines.append("")
    lines.append(heading)
    lines.append("")


def _ensure_h2_section_before(
    lines: list[str],
    heading: str,
    before: str,
) -> None:
    """Ensure H2 ``heading`` exists, inserting it just before ``before``.

    If ``heading`` is already present, no-op. If ``before`` is absent, fall
    back to :func:`_ensure_h2_section` (append at end). This keeps the
    canonical index order (e.g. ``## Entities`` ahead of ``## Explorations``)
    when recovering an older index.md that predates the section.
    """
    if _get_section_bounds(lines, heading) is not None:
        return
    before_bounds = _get_section_bounds(lines, before)
    if before_bounds is None:
        _ensure_h2_section(lines, heading)
        return
    # ``start`` is the line after the ``before`` heading; insert the new
    # section (heading + blank line) right before that heading line.
    insert_at = before_bounds[0] - 1
    logger.warning(
        "Wiki index is missing %r section; inserting it before %r. "
        "Check whether the file was hand-edited away from the canonical layout.",
        heading,
        before,
    )
    lines[insert_at:insert_at] = [heading, ""]


def _section_contains_link(lines: list[str], heading: str, link: str) -> bool:
    """Check whether an index entry already exists inside the named section."""
    bounds = _get_section_bounds(lines, heading)
    if bounds is None:
        return False

    start, end = bounds
    entry_prefix = f"- {link}"
    return any(line.startswith(entry_prefix) for line in lines[start:end])


def _replace_section_entry(lines: list[str], heading: str, link: str, entry: str) -> bool:
    """Replace the first matching entry within a specific section."""
    bounds = _get_section_bounds(lines, heading)
    if bounds is None:
        return False

    start, end = bounds
    entry_prefix = f"- {link}"
    for i in range(start, end):
        if lines[i].startswith(entry_prefix):
            lines[i] = entry
            return True
    return False


def _insert_section_entry(lines: list[str], heading: str, entry: str) -> bool:
    """Insert a new entry at the top of a specific section."""
    bounds = _get_section_bounds(lines, heading)
    if bounds is None:
        return False

    start, _ = bounds
    lines.insert(start, entry)
    return True


def _remove_section_entry(lines: list[str], heading: str, link: str) -> bool:
    """Remove the first entry whose line starts with ``- {link}`` in the named
    section. Returns True if an entry was removed.

    Matching is intentionally strict (prefix-only, matching the canonical
    bullet form written by ``_insert_section_entry`` and friends). An earlier
    substring fallback could wrongly delete sibling bullets whose brief text
    referenced the removed link.
    """
    bounds = _get_section_bounds(lines, heading)
    if bounds is None:
        return False

    start, end = bounds
    entry_prefix = f"- {link}"
    for i in range(start, end):
        if lines[i].startswith(entry_prefix):
            del lines[i]
            return True
    return False


def _write_summary(
    wiki_dir: Path,
    doc_name: str,
    summary: str,
    doc_type: str = "short",
    description: str = "",
    *,
    full_text: str | None = None,
) -> None:
    """Write summary page with frontmatter."""
    check_model_stop()
    parts = frontmatter.split(summary)
    if parts is not None:
        _, summary = parts
        summary = summary.lstrip("\n")
    summaries_dir = wiki_dir / "summaries"
    summaries_dir.mkdir(parents=True, exist_ok=True)
    target = summaries_dir / f"{doc_name}.md"
    if doc_type != "short" and full_text is not None:
        original = (wiki_dir / full_text).resolve()
        if (
            not full_text.startswith("sources/")
            or not original.is_relative_to((wiki_dir / "sources").resolve())
            or not original.is_file()
        ):
            raise ValueError("Summary pointer must identify this document's retained original")
        retained = frontmatter.split(target.read_text("utf-8")) if target.exists() else None
        block = retained[0] if retained else "---\n---\n"
        for key, value in (
            ("type", "Summary"),
            ("doc_type", doc_type),
            ("full_text", full_text),
            ("description", description),
        ):
            block = _set_fm_line(block, key, value)
        atomic_write_text(target, block + "\n" + summary)
        return
    ext = "md" if doc_type == "short" else "json"
    fm_lines = [_yaml_kv_line("type", "Summary")]
    if description:
        fm_lines.append(_yaml_kv_line("description", description))
    fm_lines.append(f"doc_type: {doc_type}")
    fm_lines.append(_yaml_kv_line("full_text", f"sources/{doc_name}.{ext}"))
    fm_block = "---\n" + "\n".join(fm_lines) + "\n---\n\n"
    atomic_write_text(summaries_dir / f"{doc_name}.md", fm_block + summary)


_SAFE_NAME_RE = re.compile(r"[^\w\-]")


def _sanitize_concept_name(name: str) -> str:
    """Sanitize a concept name for safe use as a filename."""
    name = unicodedata.normalize("NFKC", name)
    sanitized = _SAFE_NAME_RE.sub("-", name).strip("-")
    return sanitized or "unnamed-concept"


_yaml_kv_line = frontmatter.kv_line
_yaml_list_line = frontmatter.list_line
_parse_yaml_list_value = frontmatter.parse_list_value


def _write_concept(
    wiki_dir: Path,
    name: str,
    content: str,
    source_file: str,
    is_update: bool,
    brief: str = "",
    *,
    preserve_body: bool = False,
) -> None:
    """Write or update a concept page, managing the sources frontmatter."""
    check_model_stop()
    concepts_dir = wiki_dir / "concepts"
    concepts_dir.mkdir(parents=True, exist_ok=True)
    safe_name = _sanitize_concept_name(name)
    path = (concepts_dir / f"{safe_name}.md").resolve()
    if not path.is_relative_to(concepts_dir.resolve()):
        logger.warning("Concept name escapes concepts dir: %s", name)
        return

    if is_update and path.exists():
        existing = path.read_bytes().decode("utf-8")
        if source_file not in existing:
            existing = _prepend_source_to_frontmatter(existing, source_file)
        # Strip frontmatter from LLM content to avoid duplicate blocks
        clean_parts = None if preserve_body else frontmatter.split(content)
        clean = clean_parts[1].lstrip("\n") if clean_parts is not None else content
        # Replace body with LLM rewrite (prompt asks for full rewrite, not delta)
        ex_parts = frontmatter.split(existing)
        if ex_parts is not None:
            fm_block, _ = ex_parts
            existing = fm_block + ("" if preserve_body else "\n") + clean
        else:
            # Malformed/absent frontmatter (opening ``---`` with no closing
            # delimiter, or no frontmatter at all): rebuild valid frontmatter
            # rather than writing a bare body. Recover any sources already
            # listed in the broken block first.
            recovered: list[str] = []
            for ln in existing.split("\n"):
                if ln.lstrip().startswith("sources:"):
                    parsed = _parse_yaml_list_value(ln)
                    if parsed:
                        recovered = parsed
                    break
            merged = [source_file] + [s for s in recovered if s != source_file]
            fm_lines = [
                _yaml_kv_line("type", "Concept"),
                _yaml_list_line("sources", merged),
            ]
            if brief:
                fm_lines.append(_yaml_kv_line("description", brief))
            existing = frontmatter.block(fm_lines) + clean
            atomic_write_text(path, existing)
            return
        # Guarantee type + refresh description on update; remove legacy brief:.
        ex_parts2 = frontmatter.split(existing)
        if ex_parts2 is not None:
            fm_block, body = ex_parts2
            fm_block = _set_fm_line(fm_block, "type", "Concept")
            if brief:
                fm_block = _set_fm_line(fm_block, "description", brief)
            # Drop legacy brief: lines (migrated to description:).
            fm_block = frontmatter.drop_line(fm_block, "brief")
            existing = fm_block + body
        atomic_write_text(path, existing)
    else:
        clean_parts = frontmatter.split(content)
        if clean_parts is not None:
            content = clean_parts[1].lstrip("\n")
        fm_lines = [
            _yaml_kv_line("type", "Concept"),
            _yaml_list_line("sources", [source_file]),
        ]
        if brief:
            fm_lines.append(_yaml_kv_line("description", brief))
        fm_block = "---\n" + "\n".join(fm_lines) + "\n---\n\n"
        atomic_write_text(path, fm_block + content)


def _write_entity(
    wiki_dir: Path,
    name: str,
    content: str,
    source_file: str,
    is_update: bool,
    brief: str = "",
    type_: str = "other",
    aliases: list[str] | None = None,
    *,
    preserve_body: bool = False,
) -> None:
    """Write or update an entity page in entities/, managing frontmatter.

    Frontmatter fields: ``sources`` (list), ``type`` (one of the entity
    enum, capitalized on write), ``description`` (one-liner), and optional
    ``aliases`` (list, omitted when empty). On update the new source is prepended and the body replaced
    with the LLM rewrite; ``type`` is preserved from the new write.
    """
    check_model_stop()
    entities_dir = wiki_dir / "entities"
    entities_dir.mkdir(parents=True, exist_ok=True)
    safe_name = _sanitize_concept_name(name)
    path = (entities_dir / f"{safe_name}.md").resolve()
    if not path.is_relative_to(entities_dir.resolve()):
        logger.warning("Entity name escapes entities dir: %s", name)
        return

    # Strip any frontmatter the LLM body may carry.
    clean_parts = None if preserve_body else frontmatter.split(content)
    clean = clean_parts[1].lstrip("\n") if clean_parts is not None else content

    def _build_entity_frontmatter(sources: list[str]) -> str:
        fm_lines = [_yaml_list_line("sources", sources)]
        fm_lines.append(_yaml_kv_line("type", (type_ or "other").title()))
        if brief:
            fm_lines.append(_yaml_kv_line("description", brief))
        if aliases:
            fm_lines.append(_yaml_list_line("aliases", aliases))
        return "---\n" + "\n".join(fm_lines) + "\n---\n\n"

    if is_update and path.exists():
        existing = path.read_bytes().decode("utf-8")
        if source_file not in existing:
            existing = _prepend_source_to_frontmatter(existing, source_file)
        ex_parts = frontmatter.split(existing)
        if ex_parts is not None:
            fm_block, _ = ex_parts
            fm_block = _set_fm_line(fm_block, "description", brief) if brief else fm_block
            fm_block = _set_fm_line(fm_block, "type", type_.title()) if type_ else fm_block
            # Drop any legacy ``brief:`` key (migrated to ``description:``),
            # mirroring _write_concept's update path.
            fm_block = frontmatter.drop_line(fm_block, "brief")
            existing = fm_block + ("" if preserve_body else "\n") + clean
        else:
            # Malformed/absent frontmatter (opening ``---`` with no closing
            # delimiter, or no frontmatter at all): rebuild valid frontmatter
            # rather than writing a body-only page. Recover any sources already
            # listed in the broken block first — otherwise a multi-source
            # entity would be truncated to just this document.
            recovered: list[str] = []
            for ln in existing.split("\n"):
                if ln.lstrip().startswith("sources:"):
                    parsed = _parse_yaml_list_value(ln)
                    if parsed:
                        recovered = parsed
                    break
            merged = [source_file] + [s for s in recovered if s != source_file]
            existing = _build_entity_frontmatter(merged) + clean
        atomic_write_text(path, existing)
        return

    atomic_write_text(path, _build_entity_frontmatter([source_file]) + clean)


_set_fm_line = frontmatter.set_line


def _prepend_source_to_frontmatter(text: str, source_file: str) -> str:
    """Prepend ``source_file`` to the inline ``sources:`` list in YAML frontmatter.

    Creates the frontmatter or the ``sources:`` line if missing. Returns the
    text unchanged if ``source_file`` is already present in the list, or if
    the frontmatter is malformed (no closing ``---``).
    """
    if not text.startswith("---"):
        return f"---\n{_yaml_list_line('sources', [source_file])}\n---\n\n" + text

    parts = frontmatter.split(text)
    if parts is None:
        return text

    fm_block, body = parts
    # Strip the trailing closing delimiter to get the prefix lines (opening
    # "---" + content lines), then re-append it. `frontmatter.split` leaves the
    # closing at the end of fm_block as either "\n---\n" or a bare "\n---" (when
    # the page ends at the delimiter with no trailing newline). Assuming only
    # "\n---\n" would, for the bare form, make the strip below collapse the
    # whole block and drop every existing frontmatter key.
    closing = "\n---\n" if fm_block.endswith("\n---\n") else "\n---"
    fm_prefix = fm_block[: -len(closing)]
    fm_lines = fm_prefix.split("\n")

    for i, line in enumerate(fm_lines):
        if not line.lstrip().startswith("sources:"):
            continue
        items = _parse_yaml_list_value(line)
        if items is None:
            return text
        if source_file in items:
            return text
        items.insert(0, source_file)
        fm_lines[i] = _yaml_list_line("sources", items)
        return "\n".join(fm_lines) + closing + body

    fm_lines.insert(1, _yaml_list_line("sources", [source_file]))
    return "\n".join(fm_lines) + closing + body


def _remove_source_from_frontmatter(text: str, source_file: str) -> tuple[str, bool]:
    """Remove ``source_file`` from the inline ``sources:`` list in YAML frontmatter.

    Returns ``(rewritten_text, sources_now_empty)``. ``sources_now_empty`` is
    True when ``source_file`` was the only remaining item in the list (callers
    can use this to decide whether to delete the page entirely).

    If the frontmatter is missing, malformed, has no ``sources:`` line, or
    the source is not present in the list, returns ``(text, False)``.
    """
    if not text.startswith("---"):
        return text, False

    parts = frontmatter.split(text)
    if parts is None:
        return text, False

    fm_block, body = parts
    # See _prepend_source_to_frontmatter: the closing delimiter may be "\n---\n"
    # or a bare "\n---" (no trailing newline); strip whichever is present so the
    # existing frontmatter lines (and the sources: line we need) are preserved.
    closing = "\n---\n" if fm_block.endswith("\n---\n") else "\n---"
    fm_prefix = fm_block[: -len(closing)]
    fm_lines = fm_prefix.split("\n")

    for i, line in enumerate(fm_lines):
        if not line.lstrip().startswith("sources:"):
            continue
        items = _parse_yaml_list_value(line)
        if items is None:
            return text, False
        if source_file not in items:
            return text, False
        items.remove(source_file)
        fm_lines[i] = _yaml_list_line("sources", items)
        return "\n".join(fm_lines) + closing + body, len(items) == 0

    return text, False


def _backlink_summary_pages(
    wiki_dir: Path,
    doc_name: str,
    slugs: list[str],
    *,
    page_dir: str,
    section: str,
) -> None:
    """Append missing ``[[{page_dir}/slug]]`` wikilinks to the summary page.

    Closes the bidirectional link the pages already hold toward the summary,
    inserting them under ``section`` (created if absent). Shared by the
    concept and entity summary-backlink wrappers below.
    """
    check_model_stop()
    summary_path = wiki_dir / "summaries" / f"{doc_name}.md"
    if not summary_path.exists():
        return

    text = summary_path.read_text(encoding="utf-8")
    missing = [slug for slug in slugs if f"[[{page_dir}/{slug}]]" not in text]
    if not missing:
        return

    lines = text.split("\n")
    _ensure_h2_section(lines, section, quiet=True)
    for slug in reversed(missing):
        _insert_section_entry(lines, section, f"- [[{page_dir}/{slug}]]")
    atomic_write_text(summary_path, "\n".join(lines))


def _backlink_pages(
    wiki_dir: Path,
    doc_name: str,
    slugs: list[str],
    *,
    page_dir: str,
) -> None:
    """Append the source summary wikilink to each page under '## Related
    Documents'. Shared by the concept and entity page-backlink wrappers."""
    link = f"[[summaries/{doc_name}]]"
    pages_dir = wiki_dir / page_dir

    for slug in slugs:
        path = pages_dir / f"{slug}.md"
        if not path.exists():
            continue
        text = path.read_bytes().decode("utf-8")
        if link in text:
            continue
        lines = text.split("\n")
        _ensure_h2_section(lines, "## Related Documents", quiet=True)
        _insert_section_entry(lines, "## Related Documents", f"- {link}")
        atomic_write_text(path, "\n".join(lines))


def _backlink_summary(wiki_dir: Path, doc_name: str, concept_slugs: list[str]) -> None:
    """Link the summary page back to every related concept (no LLM call)."""
    check_model_stop()
    _backlink_summary_pages(
        wiki_dir,
        doc_name,
        concept_slugs,
        page_dir="concepts",
        section="## Related Concepts",
    )


def _backlink_concepts(wiki_dir: Path, doc_name: str, concept_slugs: list[str]) -> None:
    """Link every related concept page back to the source summary (no LLM call)."""
    _backlink_pages(wiki_dir, doc_name, concept_slugs, page_dir="concepts")


def _backlink_summary_entities(wiki_dir: Path, doc_name: str, entity_slugs: list[str]) -> None:
    """Link the summary page back to every related entity under '## Entities'."""
    check_model_stop()
    _backlink_summary_pages(
        wiki_dir,
        doc_name,
        entity_slugs,
        page_dir="entities",
        section="## Entities",
    )


def _backlink_entities(wiki_dir: Path, doc_name: str, entity_slugs: list[str]) -> None:
    """Link every related entity page back to the source summary (no LLM call)."""
    _backlink_pages(wiki_dir, doc_name, entity_slugs, page_dir="entities")


def _remove_doc_from_pages(
    wiki_dir: Path,
    doc_name: str,
    *,
    page_dir: str,
    keep_empty: bool = False,
) -> dict[str, list[str]]:
    """Update or delete pages in ``page_dir`` affected by removing a document.

    For each ``{page_dir}/*.md`` whose frontmatter ``sources:`` lists
    ``summaries/{doc_name}``:

    - Remove that source from the frontmatter list.
    - Remove any ``- [[summaries/{doc_name}]]`` entries from the
      ``## Related Documents`` section.
    - Remove any standalone ``See also: [[summaries/{doc_name}]]`` lines
      (left by earlier compilers).
    - If the ``sources:`` list becomes empty AND ``keep_empty`` is False,
      delete the page entirely.

    Shared by the concept and entity removal wrappers so the cleanup (in
    particular the standalone ``See also:`` strip) can never drift between
    the two page types.

    Returns ``{"modified": [slugs...], "deleted": [slugs...]}``.
    """
    pages_dir = wiki_dir / page_dir
    if not pages_dir.is_dir():
        return {"modified": [], "deleted": []}

    source_file = f"summaries/{doc_name}.md"
    bare_source = f"summaries/{doc_name}"
    link = f"[[{bare_source}]]"

    modified: list[str] = []
    deleted: list[str] = []

    for path in sorted(pages_dir.glob("*.md")):
        text = path.read_bytes().decode("utf-8")
        # Cheap filter: skip pages that don't reference the doc at all.
        if source_file not in text and bare_source not in text:
            continue

        new_text, sources_empty = _remove_source_from_frontmatter(text, source_file)

        # Drop the doc's entry from the "## Related Documents" section.
        if link in new_text:
            lines = new_text.split("\n")
            while _remove_section_entry(lines, "## Related Documents", link):
                pass
            new_text = "\n".join(lines)

        # Drop standalone "See also: [[summaries/{doc_name}]]" lines.
        # The legacy form is a
        # paragraph: preceded by a blank line and trailed by either a
        # newline or end-of-string. The first regex matches that shape
        # exactly, preserving one trailing newline so paragraph spacing
        # in surrounding content survives.
        new_text = re.sub(
            rf"\n\n[ \t]*See also:[ \t]*\[\[{re.escape(bare_source)}\]\][ \t]*(\n|\Z)",
            r"\1",
            new_text,
        )
        # Fallback for hand-edited inline "See also:" lines that lack the
        # paragraph-break separator above. Bounded to a single line via
        # `[ \t]` and an optional trailing newline.
        new_text = re.sub(
            rf"^[ \t]*See also:[ \t]*\[\[{re.escape(bare_source)}\]\][ \t]*\n?",
            "",
            new_text,
            flags=re.MULTILINE,
        )

        if sources_empty and not keep_empty:
            path.unlink()
            deleted.append(path.stem)
        elif new_text != text:
            atomic_write_text(path, new_text)
            modified.append(path.stem)

    return {"modified": modified, "deleted": deleted}


def remove_doc_from_concept_pages(
    wiki_dir: Path,
    doc_name: str,
    *,
    keep_empty: bool = False,
) -> dict[str, list[str]]:
    """Update or delete concept pages affected by removing a document.

    ``keep_empty`` retains concept pages whose only source was the removed
    doc (leaving ``sources: []``) — useful when the doc is being replaced by
    a newer version that will repopulate the source on the next ``ultrakb
    add``. Returns ``{"modified": [slugs...], "deleted": [slugs...]}``.
    """
    return _remove_doc_from_pages(
        wiki_dir,
        doc_name,
        page_dir="concepts",
        keep_empty=keep_empty,
    )


def remove_doc_from_entity_pages(
    wiki_dir: Path,
    doc_name: str,
    *,
    keep_empty: bool = False,
) -> dict[str, list[str]]:
    """Update or delete entity pages affected by removing a document.

    Mirrors ``remove_doc_from_concept_pages`` for the entities/ directory.
    Returns ``{"modified": [...], "deleted": [...]}``.
    """
    return _remove_doc_from_pages(
        wiki_dir,
        doc_name,
        page_dir="entities",
        keep_empty=keep_empty,
    )


def remove_doc_from_index(
    wiki_dir: Path,
    doc_name: str,
    concept_slugs_deleted: list[str],
    entity_slugs_deleted: list[str] | None = None,
) -> None:
    """Remove the document's entry from ``index.md`` along with any concept
    and entity entries for pages that were deleted as a side effect.

    No-op when ``index.md`` doesn't exist. Section headings are kept even
    when their last entry is removed — adding a new doc later repopulates
    them.
    """
    index_path = wiki_dir / "index.md"
    if not index_path.exists():
        return

    lines = index_path.read_text(encoding="utf-8").split("\n")

    doc_link = f"[[summaries/{doc_name}]]"
    while _remove_section_entry(lines, "## Documents", doc_link):
        pass

    for slug in concept_slugs_deleted:
        concept_link = f"[[concepts/{slug}]]"
        while _remove_section_entry(lines, "## Concepts", concept_link):
            pass

    for slug in entity_slugs_deleted or []:
        entity_link = f"[[entities/{slug}]]"
        while _remove_section_entry(lines, "## Entities", entity_link):
            pass

    atomic_write_text(index_path, "\n".join(lines))


def _update_index(
    wiki_dir: Path,
    doc_name: str,
    concept_names: list[str],
    doc_brief: str = "",
    concept_briefs: dict[str, str] | None = None,
    doc_type: str = "short",
    entity_names: list[str] | None = None,
    entity_meta: dict[str, tuple[str, str]] | None = None,
) -> None:
    """Append document and concept entries to index.md.

    When ``doc_brief`` or entries in ``concept_briefs`` are provided, entries
    are written as ``- [[link]] (type) — brief text``. Existing entries are
    detected within their own section by exact entry prefix and skipped to
    avoid duplicates.
    ``doc_type`` is ``"short"`` or ``"pageindex"`` — shown in the entry so the
    query agent knows how to access detailed content.
    """
    check_model_stop()
    if concept_briefs is None:
        concept_briefs = {}

    index_path = wiki_dir / "index.md"
    if not index_path.exists():
        atomic_write_text(index_path, INDEX_SEED)

    lines = index_path.read_text(encoding="utf-8").split("\n")

    _ensure_h2_section(lines, "## Documents")
    if concept_names:
        _ensure_h2_section(lines, "## Concepts")

    doc_link = f"[[summaries/{doc_name}]]"
    if not _section_contains_link(lines, "## Documents", doc_link):
        doc_entry = f"- {doc_link} ({doc_type})"
        if doc_brief:
            doc_entry += f" — {doc_brief}"
        _insert_section_entry(lines, "## Documents", doc_entry)

    for name in concept_names:
        concept_link = f"[[concepts/{name}]]"
        concept_entry = f"- {concept_link}"
        if name in concept_briefs:
            concept_entry += f" — {concept_briefs[name]}"
        if _section_contains_link(lines, "## Concepts", concept_link):
            if name in concept_briefs:
                _replace_section_entry(lines, "## Concepts", concept_link, concept_entry)
        else:
            _insert_section_entry(lines, "## Concepts", concept_entry)

    entity_names = entity_names or []
    entity_meta = entity_meta or {}
    if entity_names:
        # Keep canonical order: Entities sits before Explorations. On an older
        # index.md that predates the Entities section, plain ``_ensure_h2_section``
        # would append it after Explorations.
        _ensure_h2_section_before(lines, "## Entities", "## Explorations")
    for name in entity_names:
        link = f"[[entities/{name}]]"
        # Callers always populate entity_meta alongside entity_names; the
        # default is a defensive fallback, never hit in practice.
        etype, brief = entity_meta.get(name, ("other", ""))
        entry = f"- {link} ({etype})"
        if brief:
            entry += f" — {brief}"
        if _section_contains_link(lines, "## Entities", link):
            _replace_section_entry(lines, "## Entities", link, entry)
        else:
            _insert_section_entry(lines, "## Entities", entry)

    atomic_write_text(index_path, "\n".join(lines))


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

MAX_DOCUMENT_PLANNING_CHARS = 12000

DEFAULT_COMPILE_CONCURRENCY = 5

COMPILE_PROFILES = frozenset({"standard", "fast"})
DEFAULT_COMPILE_PROFILE = "standard"
FAST_MAX_CONCEPTS_PER_DOC = 3
FAST_MAX_ENTITIES_PER_DOC = 3


def resolve_compile_profile(
    config: Mapping[str, Any] | None = None,
    explicit: str | None = None,
) -> str:
    """Resolve compile profile ('standard' or 'fast') from explicit arg, env, or config."""
    raw = explicit
    if raw is None:
        raw = os.environ.get("ULTRAKB_COMPILE_PROFILE")
    if not raw and config is not None:
        raw = config.get("compile_profile")
    if isinstance(raw, str) and raw.strip():
        normalized = raw.strip().lower()
        if normalized in COMPILE_PROFILES:
            return normalized
        logger.warning(
            "Unknown compile_profile %r; falling back to %r", raw, DEFAULT_COMPILE_PROFILE
        )
    return DEFAULT_COMPILE_PROFILE


def _apply_fast_compile_profile(plan: Any) -> None:
    """Trim fan-out and demote non-essential update reruns to cross-links in 'fast' profile."""
    for group, limit in (
        (plan.concepts, FAST_MAX_CONCEPTS_PER_DOC),
        (plan.entities, FAST_MAX_ENTITIES_PER_DOC),
    ):
        if len(group.create) > limit:
            group.create = group.create[:limit]
        if group.update:
            for item in group.update:
                slug = _sanitize_concept_name(item["name"])
                if slug not in group.related:
                    group.related.append(slug)
            group.update = []


def _format_known_targets(targets: set[str]) -> str:
    """Format the whitelist as a bulleted Markdown list for prompt injection."""
    if not targets:
        return "(none yet — do not use any [[wikilinks]] in your output)"
    return "\n".join(f"- {t}" for t in sorted(targets))


async def _compile_concepts(
    wiki_dir: Path,
    kb_dir: Path,
    model: str,
    system_msg: dict,
    doc_msg: dict,
    summary: str,
    doc_name: str,
    max_concurrency: int,
    doc_brief: str = "",
    doc_type: str = "short",
    rewrite_summary: bool = False,
    entity_types: list[str] | None = None,
    bundle=None,
    source_windows=None,
    current_original: dict | None = None,
    compact_doc_msg: dict | None = None,
    force_partition_planning: bool = False,
    compile_profile: str = DEFAULT_COMPILE_PROFILE,
    retry_paths: tuple[str, ...] = (),
    retained_plan=None,
) -> None:
    """Shared Steps 2-4: concepts plan → generate/update → index.

    Uses ``_CONCEPTS_PLAN_USER`` to get a plan with create/update/related
    actions, then executes each action type accordingly. Concept bodies are
    generated in memory, scrubbed of unresolved wikilinks, and only then
    written to disk. When ``rewrite_summary=True`` (short-doc path), the first summary is
    retained and its navigation links are assembled after page generation.
    """
    # Effective entity types for this compile (config-driven; defaults to the
    # canonical enum when unset, keeping behavior byte-identical to today).
    if entity_types is None:
        entity_types = list(_ENTITY_TYPE_LIST)
    types_str = ", ".join(entity_types)
    valid_types = frozenset(entity_types)

    # --- Step 2: Get concepts plan (A cached) ---
    concept_briefs = _read_concept_briefs(wiki_dir)
    entity_briefs = _read_entity_briefs(wiki_dir)

    from ultrakb.agent.compile_messages import planning_messages
    from ultrakb.agent.source_windows import CompileSourceWindows

    source_windows = source_windows or CompileSourceWindows(wiki_dir, doc_name, kb_dir=kb_dir)
    if current_original is None and doc_type == "short":
        current_original = source_windows.current_original_message()
    if current_original is not None:
        current_original = {
            **current_original,
            "content": _cached_text(current_original["content"]),
        }
    plan_messages = planning_messages(
        system_msg,
        doc_msg,
        summary,
        concept_briefs=concept_briefs,
        entity_briefs=entity_briefs,
        entity_types=entity_types,
        long=doc_type == "pageindex",
    )

    from ultrakb.agent.compile_plan import request_compile_plan
    from ultrakb.compile_checkpoints import digest, document_checkpoints

    checkpoints = document_checkpoints(kb_dir, source_windows.view_id, doc_name)
    from ultrakb.agent.compile_capacity import compile_capacity
    from ultrakb.agent.planning_capacity import fit_planning_messages
    from ultrakb.model_tokenizer import ContextCapacityError

    plan_capacity = compile_capacity(kb_dir, model, bundle)

    def send_plan(messages, stage="concepts-plan"):
        return _llm_call(
            model, messages, stage, response_format=_JSON_RESPONSE_FORMAT, bundle=bundle
        )

    def request_plan(correction):
        messages = plan_messages + ([{"role": "user", "content": correction}] if correction else [])
        messages = fit_planning_messages(
            messages, plan_capacity, compact_document_message=compact_doc_msg
        )
        return send_plan(messages)

    if retry_paths and retained_plan is None:
        plan_messages[-1] = {
            **plan_messages[-1],
            "content": plan_messages[-1]["content"]
            + (
                "\nPlan only these deferred pages, using these exact file slugs: "
                + ", ".join(retry_paths)
            ),
        }
    if retained_plan is None:
        try:
            if force_partition_planning:
                report_compile_issue("compile_planning_partition_preflight")
            plan_messages = fit_planning_messages(
                plan_messages, plan_capacity, compact_document_message=compact_doc_msg
            )
            plan = request_compile_plan(
                request_plan,
                _parse_json,
                validate_updates=lambda plan: source_windows.validate_updates(
                    plan, long=doc_type == "pageindex"
                ),
                existing={
                    kind: {path.stem for path in (wiki_dir / kind).glob("*.md")}
                    for kind in ("concepts", "entities")
                },
                entity_types=valid_types,
                sanitize=_sanitize_concept_name,
                checkpoints=checkpoints,
                request_digest=digest([plan_messages, source_windows.original_identity()]),
            )
        except ContextCapacityError:
            from ultrakb.agent.compile_plan import CompilePlanError
            from ultrakb.agent.partition_planning import partitioned_plan

            report_compile_issue("compile_planning_partitioned")
            try:
                plan = partitioned_plan(
                    system=system_msg,
                    windows=source_windows,
                    fits=plan_capacity,
                    send=send_plan,
                    entity_types=entity_types,
                    sanitize=_sanitize_concept_name,
                    checkpoints=checkpoints,
                    wiki_dir=wiki_dir,
                )
            except CompilePlanError as error:
                report_compile_issue(error.code, "concepts", "entities")
                raise
            except ContextCapacityError:
                report_compile_issue("compile_planning_capacity_exceeded", "concepts", "entities")
                raise
    else:
        plan = retained_plan
    from ultrakb.execution_budget import admit_compile_plan

    if retry_paths:
        from ultrakb.agent.deferred_compilation import select_deferred_actions

        plan = select_deferred_actions(plan, wiki_dir, retry_paths, _sanitize_concept_name)
    elif compile_profile == "fast":
        _apply_fast_compile_profile(plan)

    create_items, update_items, related_items = (
        plan.concepts.create,
        plan.concepts.update,
        plan.concepts.related,
    )
    entity_create, entity_update, entity_related = (
        plan.entities.create,
        plan.entities.update,
        plan.entities.related,
    )

    if (
        not create_items
        and not update_items
        and not related_items
        and not entity_create
        and not entity_update
        and not entity_related
    ):
        from ultrakb.agent.compile_delivery import publish_compile_results

        publish_compile_results(
            wiki_dir,
            doc_name,
            plan,
            summary=summary,
            doc_brief=doc_brief,
            doc_type=doc_type,
            rewrite_summary=rewrite_summary,
            original_path=source_windows.original_path if doc_type != "short" else None,
        )
        return

    # Build the whitelist of valid wikilink targets the LLM may emit. It
    # combines what already exists on disk with what *this* round will
    # produce (plan.create + plan.update + plan.related), plus the
    # summary about to be written for this document.
    planned_slugs = {_sanitize_concept_name(c["name"]) for c in create_items + update_items} | {
        _sanitize_concept_name(s) for s in related_items
    }
    entity_planned = {_sanitize_concept_name(e["name"]) for e in entity_create + entity_update} | {
        _sanitize_concept_name(s) for s in entity_related
    }
    known_targets: set[str] = (
        list_existing_wiki_targets(wiki_dir)
        | {f"concepts/{s}" for s in planned_slugs}
        | {f"entities/{s}" for s in entity_planned}
        | {f"summaries/{doc_name}"}
    )
    known_targets_str = _format_known_targets(known_targets)

    # Third cache breakpoint: the whitelist of valid wikilink targets. By
    # carrying this list in its own cached user message — placed between
    # summary_msg (BP2) and each per-concept user turn — every concept
    # generation call and the summary-rewrite call reuses the whitelist
    # tokens from cache instead of re-billing them on every request. This
    # matters as the KB grows (the list can reach 5-10k tokens for a
    # 500-concept wiki). Plan call deliberately omits this message — at
    # plan time the whitelist isn't known yet, and plan uses concept_briefs
    # via _CONCEPTS_PLAN_USER instead.
    known_targets_msg = {
        "role": "user",
        "content": _cached_text(
            _KNOWN_TARGETS_USER.format(
                known_targets=known_targets_str,
            )
        ),
    }

    from ultrakb.agent.link_registry import FrozenLinkRegistry

    link_registry = FrozenLinkRegistry.capture(
        wiki_dir,
        known_targets,
        planned=[
            {**item, "path": f"{kind}/{_sanitize_concept_name(item['name'])}"}
            for kind, items in (("concepts", create_items), ("entities", entity_create))
            for item in items
        ],
    )

    # Prepare every new page before starting concurrent model calls. Existing
    # summaries and the accepted concepts plan retain their request identities.
    from ultrakb.agent.create_generation import prepare_page_creation

    creations = {}
    from ultrakb.agent.compile_contract import legacy_prompts, request_version

    concept_template = (
        legacy_prompts()["concept_page"] if request_version() == 1 else _CONCEPT_PAGE_USER
    )
    for kind, items, template in (
        ("concepts", create_items, concept_template),
        ("entities", entity_create, _ENTITY_PAGE_USER),
    ):
        for item in items:
            originals = source_windows.prepare(item, long=doc_type == "pageindex")
            if doc_type == "pageindex" and not originals.has_original:
                creations[(kind, item["name"])] = originals.navigation_page(
                    item.get("title", item["name"]), doc_name
                )
                continue
            creations[(kind, item["name"])] = prepare_page_creation(
                windows=source_windows,
                originals=originals,
                model=model,
                bundle=bundle,
                system_message=system_msg,
                current_original=current_original,
                known_targets_message=known_targets_msg,
                task_message={
                    "role": "user",
                    "content": template.format(
                        title=item.get("title", item["name"]),
                        doc_name=doc_name,
                        update_instruction="",
                        type=item.get("type", "other"),
                    ).replace("__ENTITY_TYPES__", types_str),
                },
                page=f"{kind}/{_sanitize_concept_name(item['name'])}.md",
                checkpoints=checkpoints,
                link_registry=link_registry,
            )
    admit_compile_plan(
        plan,
        rewrite_summary=rewrite_summary,
        missing_creates=sum(c.missing for c in creations.values() if not isinstance(c, tuple)),
    )
    semaphore = asyncio.Semaphore(max_concurrency)

    async def _gen_create(concept: dict) -> tuple[str, str, bool, str]:
        name = concept["name"]
        creation = creations[("concepts", name)]
        if isinstance(creation, tuple):
            brief, content = creation
        else:
            async with semaphore:
                obj = await creation.generate()
            brief, content = obj.get("description", ""), obj["content"]
        _require_nonempty_content(content, name)
        return name, content, False, brief

    async def _gen_existing(item: dict, kind: str, template: str):
        from ultrakb.agent.update_generation import generate_page_update

        name = item["name"]
        relative = f"{kind}/{_sanitize_concept_name(name)}.md"
        path = wiki_dir / relative
        original = path.read_bytes().decode("utf-8")
        originals = source_windows.prepare(item, relative, long=doc_type == "pageindex")
        originals.require_update(relative)
        from ultrakb.agent.page_figures import START

        figures = source_windows.page_figures(originals.windows, long=doc_type == "pageindex")
        patch = PageUpdate(
            original,
            known_targets=known_targets,
            allowed_types=valid_types if kind == "entities" else None,
            source_ranges=figures.ids if figures.figures or START in original else None,
        )
        async with semaphore:
            return await generate_page_update(
                patch=patch,
                originals=originals,
                windows=source_windows,
                page_path=path,
                model=model,
                bundle=bundle,
                system_message=system_msg,
                current_original=current_original,
                known_targets_message=known_targets_msg,
                link_registry=link_registry,
                task_message={
                    "role": "user",
                    "content": template.format(
                        title=item.get("title", name),
                        type=item.get("type", "other"),
                        doc_name=doc_name,
                        existing_content="See captured editable blocks.",
                        brief=item.get("brief", "Assess the contribution in supplied originals."),
                    ).replace("__ENTITY_TYPES__", types_str),
                },
            )

    async def _gen_update(concept: dict) -> tuple[str, str | UnchangedPage, bool, str]:
        result = await _gen_existing(concept, "concepts", _CONCEPT_UPDATE_USER)
        if isinstance(result, UnchangedPage):
            return concept["name"], result, True, ""
        return concept["name"], result["content"], True, result["description"]

    async def _gen_entity_create(ent: dict) -> tuple[str, str, str, str]:
        name = ent["name"]
        creation = creations[("entities", name)]
        if isinstance(creation, tuple):
            brief, content = creation
            return name, content, brief, "other"
        async with semaphore:
            obj = await creation.generate()
        brief, content = obj.get("description", ""), obj["content"]
        from ultrakb.agent.page_delivery import confirmed_entity_type

        etype_out = confirmed_entity_type(obj, valid_types)
        _require_nonempty_content(content, name, "entity")
        return name, content, brief, etype_out

    async def _gen_entity_update(ent: dict) -> tuple[str, str | UnchangedPage, str, str]:
        result = await _gen_existing(ent, "entities", _ENTITY_UPDATE_USER)
        if isinstance(result, UnchangedPage):
            return ent["name"], result, "", ""
        path = wiki_dir / "entities" / f"{_sanitize_concept_name(ent['name'])}.md"
        previous_type = str(frontmatter.parse(path.read_text()).get("type", "other")).lower()
        return (
            ent["name"],
            result["content"],
            result["description"],
            result.get("type", previous_type),
        )

    tasks = []
    tasks.extend(_gen_create(c) for c in create_items)
    tasks.extend(_gen_update(c) for c in update_items)

    # --- Step 3 (entities): build the entity task list up front so it can be
    # gathered concurrently with the concept tasks below. Entity coroutines
    # return 4-arity tuples (name, content, brief, type), so their results are
    # processed in their own loop rather than mixed with the concept tuples.
    entity_tasks = []
    entity_tasks.extend(_gen_entity_create(e) for e in entity_create)
    entity_tasks.extend(_gen_entity_update(e) for e in entity_update)

    # Concepts and entities are independent and share the cached prompt
    # context + the same concurrency ``semaphore``, so overlap them in one
    # outer gather instead of running entities only after concepts finish.
    total = len(tasks)
    etotal = len(entity_tasks)
    if tasks:
        sys.stdout.write(f"    Generating {total} concept(s) (concurrency={max_concurrency})...\n")
        sys.stdout.flush()
    if entity_tasks:
        sys.stdout.write(
            f"    Generating {etotal} entity(ies) (concurrency={max_concurrency})...\n"
        )
        sys.stdout.flush()

    results, entity_results = ([], [])
    if tasks or entity_tasks:
        all_tasks = [*tasks, *entity_tasks]
        if (
            doc_type == "pageindex"
            and len(all_tasks) >= 4
            and max_concurrency > 1
            and len(known_targets) >= 150
        ):
            # Wave-1 prompt cache warmup only when the shared known-targets
            # prefix is large enough to outweigh one serial round-trip.
            first_generated = await _generate_pages(all_tasks[:1])
            rest_generated = await _generate_pages(all_tasks[1:])
            generated = [*first_generated, *rest_generated]
        else:
            generated = await _generate_pages(all_tasks)
        results, entity_results = generated[: len(tasks)], generated[len(tasks) :]

    from ultrakb.agent.compile_delivery import publish_compile_results

    publish_compile_results(
        wiki_dir,
        doc_name,
        plan,
        summary=summary,
        concept_results=results,
        entity_results=entity_results,
        doc_brief=doc_brief,
        doc_type=doc_type,
        rewrite_summary=rewrite_summary,
        original_path=source_windows.original_path if doc_type != "short" else None,
    )

    from ultrakb.compilation_report import active_compile_report

    report = active_compile_report()
    if checkpoints and not retry_paths and report and report.deferred_pages:
        from dataclasses import asdict

        resolved = asdict(plan)
        checkpoints.save("resolved-plan", digest(resolved), resolved)


def short_document_messages(
    doc_name: str,
    content: str,
    schema_md: str,
    language: str,
    *,
    original_evidence: dict | None = None,
    request_format: int | None = None,
) -> list:
    """The same first request is used for capacity estimation and compilation."""
    from ultrakb.agent.evidence_payload import project_evidence
    from ultrakb.agent.source_excerpts import SourceExcerpts

    check_model_stop()
    projected = (
        original_evidence
        if original_evidence is not None
        else project_evidence(
            {"content": content, "_qualified_tables": []}, fits=lambda payload: True
        )
    )
    structure = {
        key: projected[key]
        for key in ("native_tables", "table_interpretation", "figure_interpretation")
        if key in projected
    }
    # Keep the complete original and its excerpt offsets unchanged. Planning
    # reuses this message; the fixed protocol also identifies empty-input probes.
    document = _SUMMARY_USER.format(doc_name=doc_name, content=content)
    document += "\nOriginal structure (native-tables-v1):\n" + json.dumps(
        structure, ensure_ascii=False
    )
    return SourceExcerpts(
        [{**projected, "content": content}], request_format=request_format
    ).messages(
        [
            {
                "role": "system",
                "content": _SYSTEM_TEMPLATE.format(schema_md=schema_md, language=language),
            },
            {
                "role": "user",
                "content": _cached_text(document),
            },
        ]
    )


async def compile_short_doc(
    doc_name: str,
    source_path: Path,
    kb_dir: Path,
    model: str,
    max_concurrency: int = DEFAULT_COMPILE_CONCURRENCY,
    bundle=None,
    *,
    scope: KnowledgeScope | None = None,
    compile_profile: str | None = None,
) -> None:
    """Compile a short document using a multi-step LLM pipeline with caching.

    Step 1: Build base context A (schema + doc content), generate summary.
    Steps 2-4: Delegated to ``_compile_concepts``.
    """
    from ultrakb.config import resolve_effective_config

    config = (await asyncio.to_thread(resolve_effective_config, kb_dir))[0]
    language: str = config.get("language", "en")
    entity_types = resolve_entity_types(config)
    profile = resolve_compile_profile(config, explicit=compile_profile)

    wiki_dir = resolve_scope(kb_dir, scope, writable=True).wiki_dir
    schema_md = get_agents_md(wiki_dir)
    content = source_path.read_bytes().decode("utf-8")

    from ultrakb.agent.source_windows import CompileSourceWindows
    from ultrakb.knowledge_scope import resolve_private_scope

    selected_scope = resolve_private_scope(kb_dir, scope)
    windows = CompileSourceWindows(
        wiki_dir, doc_name, kb_dir=kb_dir, view_id=selected_scope.view_id
    )
    current_original = windows.current_original_message(content)
    original_evidence = windows.current_original_evidence(content)
    # Summary and planning reuse this prefix. Page writing receives a separate
    # original message without the summary task.
    summary_messages = short_document_messages(
        doc_name,
        content,
        schema_md,
        language,
        original_evidence=original_evidence,
    )
    system_msg, doc_msg = summary_messages[:2]

    from ultrakb.agent.compile_capacity import compile_capacity
    from ultrakb.agent.planning_capacity import preflight_planning

    force_partition_planning = preflight_planning(
        system_msg,
        doc_msg,
        wiki_dir=wiki_dir,
        entity_types=entity_types,
        fits=compile_capacity(kb_dir, model, bundle),
    )

    # --- Step 1: Generate summary (v1, held in memory) ---
    # Planning uses this draft; page writing receives the fixed originals.
    # Validated links are assembled before publication.
    from ultrakb.agent.page_response import PageResponseError
    from ultrakb.agent.source_excerpts import SourceExcerpts
    from ultrakb.compilation_report import CompilationIncomplete
    from ultrakb.compile_checkpoints import digest, document_checkpoints

    summary_excerpts = SourceExcerpts([{**(original_evidence or {}), "content": content}])
    checkpoints = document_checkpoints(kb_dir, selected_scope.view_id, doc_name)
    signature = digest(summary_messages)
    try:
        try:
            from ultrakb.agent.compile_contract import require_frozen_request

            require_frozen_request(checkpoints, "short-summary", signature)
            summary_raw = checkpoints.load("short-summary", signature) if checkpoints else None
            if summary_raw is not None:
                summary_raw = summary_excerpts.response(summary_raw, "summary-page-json")
            else:
                if checkpoints:
                    from ultrakb.agent.retained_delivery import reuse_saved_response

                    summary_raw = reuse_saved_response(
                        checkpoints,
                        "short-summary",
                        signature,
                        protocol="summary-page-json",
                        stage="summary",
                        excerpts=summary_excerpts,
                        metadata={},
                        validate=lambda raw: validate_page_delivery(
                            raw,
                            response_protocol="summary-page-json",
                            original_excerpts=summary_excerpts,
                        ),
                        decode=lambda raw, delivered: delivered,
                    )
            if summary_raw is None:
                if checkpoints:
                    checkpoints.claim_generation(
                        "short-summary", signature, stage="compile.summary"
                    )
                initial_error = None
                try:
                    summary_raw = _llm_call(
                        model,
                        summary_messages,
                        "summary",
                        response_format=_summary_format(
                            "summary-page-json", (), model, bundle, checkpoints
                        ),
                        raise_on_truncation=True,
                        bundle=bundle,
                    )
                except TruncatedResponseError as error:
                    initial_error = error
                summary_raw = await _llm_call_page_async(
                    model,
                    summary_messages,
                    "summary",
                    response_format=_JSON_RESPONSE_FORMAT,
                    initial_response=summary_raw,
                    initial_error=initial_error,
                    bundle=bundle,
                    response_protocol="summary-page-json",
                    checkpoints=checkpoints,
                    checkpoint_key="short-summary",
                    original_excerpts=summary_excerpts,
                    max_attempts=1 if profile == "fast" else 2,
                )
                if checkpoints:
                    checkpoints.save("short-summary", signature, summary_raw)
        except (PageResponseError, TruncatedResponseError) as error:
            code = getattr(error, "code", "page_truncated_response")
            report_compile_issue(code, "summary")
            raise CompilationIncomplete((code,), ("summary",), str(error)) from error
        doc_brief, summary, _ = _page_fields(summary_raw)
        figures = windows.page_figures()
        summary = figures.decorate(
            f"summaries/{doc_name}.md",
            {
                "content": summary,
                "source_ranges": list(figures.ids),
            },
        )["content"]

        # --- Steps 2-4: Concept plan → generate/update → summary → index ---
        await _compile_concepts(
            wiki_dir,
            kb_dir,
            model,
            system_msg,
            doc_msg,
            summary,
            doc_name,
            max_concurrency,
            doc_brief=doc_brief,
            doc_type="short",
            rewrite_summary=True,
            entity_types=entity_types,
            bundle=bundle,
            source_windows=windows,
            current_original=current_original,
            force_partition_planning=force_partition_planning,
            compile_profile=profile,
        )
    finally:
        # Close per-loop litellm async clients before asyncio.run tears this
        # loop down, to avoid the CLOSE-WAIT/FD leak across a long ingest.
        await _close_async_llm_clients()


async def compile_long_doc(
    doc_name: str,
    summary_path: Path,
    doc_id: str,
    kb_dir: Path,
    model: str,
    doc_description: str = "",
    max_concurrency: int = DEFAULT_COMPILE_CONCURRENCY,
    bundle=None,
    *,
    scope: KnowledgeScope | None = None,
    navigation: list[dict] | None = None,
    compile_profile: str | None = None,
) -> None:
    """Build document knowledge from every original range, then organize topic pages."""
    from ultrakb.agent.document_summary import (
        PROMPT_VERSION,
        REFERENCE_PROMPT_VERSION,
        SYSTEM_TEMPLATE,
        build_document_summary,
        planning_overview,
        summary_capacity,
    )
    from ultrakb.agent.page_response import PageResponseError
    from ultrakb.agent.planning_capacity import navigation_messages
    from ultrakb.agent.source_windows import CompileSourceWindows
    from ultrakb.compilation_report import CompilationIncomplete
    from ultrakb.config import resolve_effective_config
    from ultrakb.config_state import active_values
    from ultrakb.llm_execution import active_executor

    config = (await asyncio.to_thread(resolve_effective_config, kb_dir))[0]
    captured = active_values(kb_dir)
    executor = active_executor()
    language = config.get("language", "en")
    profile = resolve_compile_profile(config, explicit=compile_profile)
    from ultrakb.knowledge_scope import resolve_private_scope

    selected_scope = resolve_private_scope(kb_dir, scope)
    wiki_dir = selected_scope.wiki_dir
    if summary_path.resolve() != (wiki_dir / "summaries" / f"{doc_name}.md").resolve():
        raise ValueError("Summary must belong to the selected document and knowledge scope")
    schema_md = get_agents_md(wiki_dir)
    system_msg = {
        "role": "system",
        "content": _SYSTEM_TEMPLATE.format(
            schema_md=schema_md,
            language=language,
        ),
    }
    try:
        if navigation is None:
            raise ValueError("Long compilation requires its retained main-store navigation")
        windows = CompileSourceWindows(
            wiki_dir, doc_name, navigation=navigation, kb_dir=kb_dir, view_id=selected_scope.view_id
        )
        from ultrakb.compile_checkpoints import document_checkpoints

        checkpoints = document_checkpoints(kb_dir, selected_scope.view_id, doc_name)
        from ultrakb.agent.compile_capacity import compile_capacity
        from ultrakb.agent.planning_capacity import preflight_planning

        full_navigation, compact_navigation = navigation_messages(doc_name, doc_id, navigation)
        force_partition_planning = preflight_planning(
            system_msg,
            full_navigation,
            wiki_dir=wiki_dir,
            entity_types=resolve_entity_types(config),
            fits=compile_capacity(kb_dir, model, bundle),
            long=True,
            compact_document_message=compact_navigation,
        )
        credentials = executor.bindings.credentials() if executor else bundle
        fits = summary_capacity(
            {**config, "model": executor.bindings.model("compile") if executor else model},
            custom_endpoint=bool(credentials and credentials.base_url),
            tokenizer_snapshot=captured.get("tokenizer_asset") if captured else None,
            generation_options=executor.bindings.generation_options("compile")
            if executor
            else None,
            legacy_format=checkpoints.legacy_summary_format if checkpoints else False,
            base_url=credentials.base_url if credentials else None,
        )

        async def generate(
            messages: list[dict], stage: str, originals: list[dict], sections: tuple[str, ...]
        ) -> dict:
            from ultrakb.agent.document_summary import summary_request_protocol
            from ultrakb.agent.page_response import parse_summary
            from ultrakb.agent.source_excerpts import SourceExcerpts

            protocol = summary_request_protocol(messages)
            raw = await _llm_call_page_async(
                model,
                messages,
                stage,
                response_format=_JSON_RESPONSE_FORMAT,
                bundle=bundle,
                original_sources=[original["content"] for original in originals],
                original_excerpts=SourceExcerpts(originals),
                prompt_version=REFERENCE_PROMPT_VERSION
                if protocol == "summary-parts-json"
                else PROMPT_VERSION,
                response_protocol=protocol,
                expected_sections=sections,
                checkpoints=checkpoints,
                checkpoint_key=stage.replace("document-summary:", "summary:"),
                max_attempts=1 if profile == "fast" else 2,
            )
            return parse_summary(raw, sections)

        try:
            draft = await build_document_summary(
                windows,
                system_message={
                    "role": "system",
                    "content": SYSTEM_TEMPLATE.format(language=language),
                },
                generate=generate,
                fits=fits,
                checkpoints=checkpoints,
                max_concurrency=config.get("document_summary_concurrency")
                or max(1, min(int(max_concurrency), 6)),
            )
        except PageResponseError as error:
            report_compile_issue(error.code, "summary")
            if error.code == "document_summary_capacity_exceeded":
                from ultrakb.model_tokenizer import ContextCapacityError

                raise ContextCapacityError(
                    "model_capacity cannot fit a minimal complete summary request with its "
                    "repair instructions; original input and completed index are retained. "
                    "Review the input limit and tokenizer, then retry this source."
                ) from error
            raise CompilationIncomplete((error.code,), ("summary",), str(error)) from error
        summary_body, _ = strip_ghost_wikilinks(
            draft.markdown, list_existing_wiki_targets(wiki_dir) | {f"summaries/{doc_name}"}
        )
        figures = windows.page_figures(long=False)
        summary_body = figures.decorate(
            f"summaries/{doc_name}.md",
            {
                "content": summary_body,
                "source_ranges": list(figures.ids),
            },
        )["content"]
        _write_summary(
            wiki_dir,
            doc_name,
            summary_body,
            doc_type="pageindex",
            description=draft.description or doc_description,
            full_text=windows.original_path,
        )
        overview = planning_overview(draft, MAX_DOCUMENT_PLANNING_CHARS)
        doc_msg, compact_doc_msg = navigation_messages(doc_name, doc_id, navigation)
        await _compile_concepts(
            wiki_dir,
            kb_dir,
            model,
            system_msg,
            doc_msg,
            overview,
            doc_name,
            max_concurrency,
            doc_brief=draft.description or doc_description,
            doc_type="pageindex",
            entity_types=resolve_entity_types(config),
            bundle=bundle,
            source_windows=windows,
            compact_doc_msg=compact_doc_msg,
            force_partition_planning=force_partition_planning,
            compile_profile=profile,
        )
    finally:
        await _close_async_llm_clients()
