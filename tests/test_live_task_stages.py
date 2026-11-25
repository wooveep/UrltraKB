"""Tests for live task stage forwarding to RuntimeEventBus during running imports."""

from __future__ import annotations

from ultrakb.runtime.event_bus import RuntimeEventBus
from ultrakb.runtime.events import RuntimeEventType
from ultrakb.runtime.records import TaskView
from ultrakb.runtime.scheduler import _forward_progress_event
from ultrakb.runtime.task_status import serialize_task_view
from ultrakb.validation_policy import PipelineStage


def _running_view(stage: str = "preparing") -> TaskView:
    return TaskView(
        id="a" * 32,
        kb_dir="/tmp/demo-kb",
        operation="ImportFile",
        state="running",
        stage=stage,
        total=1,
        results=(),
        stop_requested=False,
        processes_reaped=False,
        current_source="/docs/glusterfs.pdf",
    )


def test_forward_activity_stages_emit_unit_stage_with_unit_id_and_label():
    bus = RuntimeEventBus()
    view = _running_view()

    for raw_stage, expected_stage, expected_label in [
        ("import.freeze.v1", PipelineStage.ACQUIRING, "固定导入输入"),
        ("import.process.v1", PipelineStage.PARSING, "转换与解析"),
        ("indexing", PipelineStage.INDEXING, "建立长文索引"),
        ("compile.generate.v1", PipelineStage.COMPILING_PAGES, "生成知识"),
        ("knowledge.publish.v1", PipelineStage.PUBLISHING, "发布知识"),
    ]:
        _forward_progress_event(
            bus,
            view,
            {"event": "activity", "data": {"stage": raw_stage, "status": "started"}},
        )
        ev = bus.history()[-1]
        assert ev.type is RuntimeEventType.UNIT_STAGE
        assert ev.source_id == "unit-0"
        assert ev.stage is expected_stage
        assert ev.status == "RUNNING"
        assert ev.message == expected_label
        assert ev.payload is not None
        assert ev.payload["name"] == "glusterfs.pdf"
        assert ev.payload["raw_stage"] == raw_stage


def test_serialize_task_view_resolves_knowledge_stage_labels():
    payload = serialize_task_view(_running_view(stage="compile.generate.v1"))
    assert payload["stage_label"] == "生成知识"
    assert payload["progress_label"] == "生成知识"
    assert payload["current_source_name"] == "glusterfs.pdf"


def test_kb_list_stays_readable_during_active_pdf_recognition_round(tmp_path):
    from contextvars import Context

    import pymupdf
    import pytest

    from ultrakb.application.knowledge_bases import get_kb_list, initialize_kb
    from ultrakb.application.recognition import retain_recognition
    from ultrakb.recognition import RecognitionBusy, prepare_pdf
    from ultrakb.recognition.store import RecognitionStore
    from ultrakb.storage.catalog_store import CatalogStore
    from ultrakb.storage.database import open_database

    kb_dir = tmp_path / "live-read-kb"
    initialize_kb(kb_dir)
    pdf_path = tmp_path / "manual.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "UltraKB concurrent read test document body text.")
    doc.save(pdf_path)
    doc.close()

    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    catalog = CatalogStore(kb_dir, identity)
    revision = catalog.admit(pdf_path, source_key="manual")

    store = RecognitionStore(kb_dir, identity)
    with store.scope("active-pdf-import-round") as owner:
        prepared = prepare_pdf(
            kb_dir,
            identity,
            revision.revision_id,
            operation_id="active-pdf-import-round",
            owner=owner,
        )
        target = retain_recognition(kb_dir, identity, prepared, owner=owner, doc_name="manual")

        # Direct catalog processing read outside the owner still enforces RecognitionBusy
        with pytest.raises(RecognitionBusy):
            Context().run(catalog.processing, target.processing_id)

        # Public KB inventory (/api/v1/list) MUST remain readable without crashing!
        listing = Context().run(get_kb_list, kb_dir)
        assert listing["document_count"] == 1
        doc_entry = listing["documents"][0]
        assert doc_entry["name"] == "manual.pdf"
        assert doc_entry["status"] == "processing"
        assert doc_entry["units"][0]["target_processing"] is None


def test_task_manager_concurrent_import_work_does_not_block_chat(tmp_path):
    from ultrakb.runtime.records import TaskView
    from ultrakb.runtime.scheduler import _Task
    from ultrakb.runtime.tasks import TaskManager

    kb_dir = (tmp_path / "chat-kb").resolve()
    kb_dir.mkdir()
    tm = TaskManager(history_dir=tmp_path / "tasks")
    try:
        import_view = TaskView(
            id="b" * 32,
            kb_dir=str(kb_dir),
            operation="ImportFile",
            state="running",
            stage="indexing",
            total=1,
            results=(),
            stop_requested=False,
            processes_reaped=False,
        )
        tm._tasks[import_view.id] = _Task(import_view)
        assert tm.has_work(kb_dir) is True
        assert tm.has_only_concurrent_import_work(kb_dir) is True

        remove_view = TaskView(
            id="c" * 32,
            kb_dir=str(kb_dir),
            operation="RemoveDocument",
            state="queued",
            stage="queued",
            total=1,
            results=(),
            stop_requested=False,
            processes_reaped=False,
        )
        tm._tasks[remove_view.id] = _Task(remove_view)
        assert tm.has_only_concurrent_import_work(kb_dir) is False
    finally:
        tm.shutdown(stop=True)
