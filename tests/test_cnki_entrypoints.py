"""The ordinary adapters and native preview use the same managed CNKI source."""

import importlib
import shutil

import pytest
from click.testing import CliRunner

pytest_plugins = ("cnki_fixtures", "test_pdf_readback")


@pytest.mark.parametrize("entry", ["cli_directory", "api", "desktop", "watch"])
def test_cnki_adapters_publish_a_single_source_with_an_internal_pdf(
    kb_dir, cnki_source, pdf_model, monkeypatch, entry
):
    from ultrakb.application.knowledge_bases import get_kb_list
    from ultrakb.documents import read_document_source

    cli = importlib.import_module("ultrakb.cli")
    monkeypatch.setattr(cli, "_setup_llm_key", lambda _: None)
    external = kb_dir / "input" / cnki_source.name
    external.parent.mkdir()
    shutil.move(cnki_source, external)
    original = external.read_bytes()
    task_result = None
    if entry == "desktop":
        from ultrakb.runtime.requests import ImportFile
        from ultrakb.runtime.tasks import TaskManager

        manager = TaskManager(history_dir=kb_dir / "task-history")
        try:
            identity = manager.submit(kb_dir, [ImportFile(str(external))])
            result = manager.wait(identity, timeout=120)
            assert result.succeeded == 1, result
            assert result.processes_reaped
            task_result = result.results[0]
        finally:
            manager.shutdown(stop=True)
            assert manager.join(10)
    elif entry == "api":
        from fastapi.testclient import TestClient

        from ultrakb.api import create_app

        monkeypatch.setattr("ultrakb.api_helpers.resolve_kb_alias", lambda _: kb_dir)
        monkeypatch.delenv("ULTRAKB_API_TOKEN", raising=False)
        with TestClient(create_app()) as client:
            response = client.post(
                "/api/v1/add",
                data={"kb": "fixture", "stream": "false"},
                files=[("files", (external.name, original, "application/octet-stream"))],
            )
        assert response.status_code == 200, response.text
        assert response.json()["added_count"] == 1
    else:
        command = ["add", str(external.parent)]
        if entry == "watch":
            watched = kb_dir / "raw" / external.name
            shutil.copy2(external, watched)
            monkeypatch.setattr(
                "ultrakb.watcher.watch_directory",
                lambda raw, callback, **options: callback([str(watched)]),
            )
            command = ["watch"]
        result = CliRunner().invoke(cli.cli, ["--kb-dir", str(kb_dir), *command])
        assert result.exit_code == 0, result.output
    documents = get_kb_list(kb_dir)["documents"]
    assert len(documents) == 1
    source = read_document_source(kb_dir, documents[0]["source_id"], pages="1")
    assert source["name"] == external.name
    assert source["cnki"]["internal_format"] == "KDH"
    assert "Original CNKI content." in source["content"]
    from native_catalog_fixtures import original_bytes, retained_pdf_bytes

    assert original_bytes(kb_dir, source["source_revision_id"]) == original
    assert retained_pdf_bytes(kb_dir, source).startswith(b"%PDF-")
    assert "office" not in source
    if task_result is not None:
        assert task_result.source_id == source["source_id"]
        assert any(
            unit.target_revision_id == source["unit_revision_id"] for unit in task_result.units
        )
    assert not external.with_suffix(".pdf").exists()


def test_native_watch_does_not_queue_derived_pdf(kb_dir, cnki_source, pdf_model):
    import time

    from test_native_watch import TaskSink, eventually

    from ultrakb.application.documents import import_document
    from ultrakb.runtime.watch import NativeWatch

    source = kb_dir / "raw" / cnki_source.name
    shutil.move(cnki_source, source)
    sink = TaskSink()
    watch = NativeWatch(kb_dir, sink, debounce=0.03, scan_interval=0.02)
    try:
        eventually(lambda: len(sink.items) == 1)
        result = import_document(kb_dir, source)
        assert result.status == "added", result.message
        sink.finish("0", revision=result.input_version)
        time.sleep(0.15)
        assert len(sink.items) == 1
    finally:
        watch.stop()
        assert watch.join(5)
