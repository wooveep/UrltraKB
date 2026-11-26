"""Generate a Word document within a single KB execution and publication."""

import asyncio
from pathlib import Path
from threading import Event
from typing import Any

from ultrakb.agent.answer_style import supports_explicit_temperature
from ultrakb.context.workers import run_blocking
from ultrakb.docx_studio.documents import publish_document, require_new_document
from ultrakb.docx_studio.generator import (
    InvalidDocxResponse,
    build_prompts,
    collect_kb_context,
    parse_docx_response,
)
from ultrakb.docx_studio.template_store import load_template_bytes
from ultrakb.docx_studio.templates import (
    BUILTIN_TEMPLATE_ID,
    _validate_slug,
    inspect_docx_template,
    render_docx_from_template,
    render_docx_preview_html,
    unfilled_placeholders,
)
from ultrakb.knowledge_scope import reading_scope
from ultrakb.llm_execution import ModelRequest
from ultrakb.locks import LockCancelled
from ultrakb.storage.artifact_store import ArtifactStore
from ultrakb.storage.database import DatabaseIdentity

from .execution import ExecutionContext
from .query_views import resolve_query_views
from .views import published_scope


async def generate_docx_document(
    kb_dir: Path,
    *,
    name: str,
    intent: str,
    template_id: str | None = None,
    replace: bool = False,
    expected: DatabaseIdentity | None = None,
) -> dict[str, Any]:
    slug = _validate_slug(name, "文档名称")
    intent = intent.strip()
    if not intent:
        raise ValueError("请填写文档生成意图与写作要求")
    chosen_template = (template_id or "").strip() or BUILTIN_TEMPLATE_ID
    stopped = Event()
    context = ExecutionContext(cancelled=stopped.is_set, storage_identity=expected)

    def generate() -> dict[str, Any]:
        with context.begin(kb_dir):
            assert context.storage_identity is not None and context.storage_execution is not None
            assert context.executor is not None and context.snapshot is not None
            store = ArtifactStore(kb_dir, context.storage_identity)
            if not replace:
                require_new_document(store, slug)
            scope = published_scope(kb_dir, cancelled=context.cancelled)
            assert scope.publication_id is not None
            template, metadata = load_template_bytes(kb_dir, chosen_template)
            with reading_scope(scope, cancelled=context.cancelled):
                selection = resolve_query_views(kb_dir, scope=scope)
                evidence = collect_kb_context(selection.views[0], intent)
            inspected = inspect_docx_template(template)
            system, user = build_prompts(
                intent=intent,
                kb_context=evidence,
                template_meta=metadata,
                inspected=inspected,
            )
            options = {}
            if supports_explicit_temperature(context.snapshot.values().get("model")):
                options["temperature"] = 0.35
            model_request = ModelRequest(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                operation="docx",
                stage="answer",
                generation_options=options,
            )
            context.executor.check_capacity_input(
                context.executor.prepare_request("answer", model_request)
            )
            try:
                completion = asyncio.run(context.executor.acomplete("answer", model_request))
            except LockCancelled:
                raise
            except (AttributeError, IndexError) as error:
                raise InvalidDocxResponse("模型返回了空的 Word 文档，请重试。") from error
            except Exception as error:
                raise RuntimeError(f"调用模型生成文档失败：{type(error).__name__}") from error
            context.check_stop()
            payload = parse_docx_response(completion.text)
            missing = unfilled_placeholders(payload, inspected["placeholders"])
            if missing:
                raise InvalidDocxResponse("模型未填写模板占位符，请重试。" + "、".join(missing))
            docx = render_docx_from_template(template, payload, inspected=inspected)
            return publish_document(
                store,
                slug=slug,
                title=payload["title"],
                template_id=chosen_template,
                template_name=str(metadata.get("name") or chosen_template),
                intent=intent,
                docx_bytes=docx,
                preview_html=render_docx_preview_html(docx),
                replace=replace,
                execution_id=context.storage_execution.execution_id,
                publication_id=scope.publication_id,
                check_cancelled=context.check_stop,
            )

    return await run_blocking(generate, on_cancel=stopped.set)
