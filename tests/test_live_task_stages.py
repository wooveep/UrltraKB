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
