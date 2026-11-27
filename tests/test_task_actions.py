"""Manual retries verify committed units; history cleanup never removes artifacts."""

import pytest
from verification_data import publish_pages

from ultrakb.application.pages import read_page
from ultrakb.runtime.requests import SavePage
from ultrakb.runtime.task_actions import preview_retry, retry_task
from ultrakb.runtime.tasks import TaskManager


@pytest.mark.parametrize("restart_state", ["queued", "dispatching", "stopped"])
def test_queued_page_retry_preserves_exact_selection_after_restart(
    kb_dir, tmp_path, monkeypatch, restart_state
):
    import shutil

    from ultrakb.runtime.requests import RetrySource

    history = tmp_path / "history"
    resumed_history = tmp_path / "after-restart"
    resumed_history.mkdir()

    def snapshot_at_spawn(self, identity, **kwargs):
        name = f"{identity.task_id}.json"
        shutil.copyfile(history / name, resumed_history / name)
        raise OSError("Simulated process exit at worker launch")

    if restart_state == "dispatching":
        monkeypatch.setattr(TaskManager, "spawn_worker_process", snapshot_at_spawn)
    else:
        monkeypatch.setattr(TaskManager, "_start", lambda self, task: None)
    request = RetrySource(
        "a" * 32,
        view_id="legacy",
        source_revision_id="b" * 32,
        deferred_page_paths=("concepts/selected.md",),
        deferred_unit_revisions=(("concepts/selected.md", "c" * 32),),
    )
    manager = TaskManager(history_dir=history)
    try:
        task_id = manager.submit(kb_dir, [request], validation_mode="strict")
        if restart_state == "dispatching":
            assert manager.wait(task_id).state == "failed"
        else:
            if restart_state == "stopped":
                manager.stop(task_id)
            shutil.copyfile(history / f"{task_id}.json", resumed_history / f"{task_id}.json")
    finally:
        manager.shutdown(stop=True)
        assert manager.join(10)

    restored = TaskManager(history_dir=resumed_history)
    try:
        preview = preview_retry(restored, task_id)
        assert restored.retry_inputs(task_id)[1] == (request,)
        if restart_state == "dispatching":
            assert not preview.allowed and "未能确认" in preview.reason
            return
        assert preview.allowed, preview.reason
        assert restored.get(task_id).queued_retry_recoverable
        new_id = retry_task(restored, preview)
        assert restored.get(new_id).retry_of == task_id
        assert restored.get_validation_mode(new_id) == "strict"
        restored.stop(new_id)
        restored.wait(new_id)
        assert restored.retry_inputs(new_id)[1] == (request,)
    finally:
        restored.shutdown(stop=True)
        assert restored.join(10)


def test_interrupted_history_can_be_reviewed_and_cleared_without_claiming_reaped(kb_dir, tmp_path):
    import json
    import uuid

    from ultrakb.runtime.records import TaskView, UnitIdentity

    history = tmp_path / "history"
    history.mkdir()
    task_id = uuid.uuid4().hex
    request = SavePage("concepts/note", "new", "old-version")
    from dataclasses import asdict

    view = TaskView(task_id, str(kb_dir), "SavePage", "running", "saving", 1, (), False, False)
    (history / f"{task_id}.json").write_text(
        json.dumps(
            {
                "view": view.summary(),
                "identities": [asdict(UnitIdentity.create(task_id, 0, str(kb_dir), request))],
            }
        )
    )
    manager = TaskManager(history_dir=history)
    try:
        restored = manager.wait(task_id)
        assert restored.state == "interrupted" and not restored.processes_reaped
        preview = preview_retry(manager, task_id)
        assert not preview.allowed and "未能确认" in preview.reason
        manager.clear_history([task_id])
        assert not manager.tasks()
        assert not (history / f"{task_id}.json").exists()
    finally:
        manager.shutdown(stop=True)
        assert manager.join(30)


def test_history_cleanup_does_not_hold_scheduler_lock(kb_dir, tmp_path, monkeypatch):
    import shutil
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    publish_pages(kb_dir, {"concepts/note.md": b"old"})
    manager = TaskManager(history_dir=tmp_path / "history")
    entered, release = Event(), Event()
    original = shutil.rmtree

    def slow_delete(path, *args, **kwargs):
        if path == manager.receipt_dir / task:
            entered.set()
            assert release.wait(10)
        return original(path, *args, **kwargs)

    try:
        task = manager.submit(
            kb_dir, [SavePage("concepts/note", "first", read_page(kb_dir, "concepts/note").version)]
        )
        assert manager.wait(task).succeeded == 1
        monkeypatch.setattr(shutil, "rmtree", slow_delete)
        with ThreadPoolExecutor(max_workers=2) as pool:
            cleanup = pool.submit(manager.clear_history, [task])
            try:
                assert entered.wait(5)
                assert pool.submit(manager.tasks).result(timeout=1)
                with pytest.raises(ValueError, match="清理"):
                    manager.retry_inputs(task)
                manager.stop(task)
                other = manager.submit(
                    kb_dir,
                    [
                        SavePage(
                            "concepts/note", "second", read_page(kb_dir, "concepts/note").version
                        )
                    ],
                )
                assert manager.wait(other, timeout=5).succeeded == 1
            finally:
                release.set()
                cleanup.result(timeout=5)
    finally:
        release.set()
        manager.shutdown(stop=True)
        assert manager.join(30)


def test_manual_retry_only_repeats_failed_units_as_a_new_task(kb_dir, tmp_path):
    first = kb_dir / "wiki/concepts/first.md"
    second = kb_dir / "wiki/concepts/second.md"
    publish_pages(
        kb_dir, {"concepts/first.md": b"first original", "concepts/second.md": b"second original"}
    )
    first_version = read_page(kb_dir, "concepts/first").version
    second_version = read_page(kb_dir, "concepts/second").version
    publish_pages(kb_dir, {"concepts/second.md": b"competing committed edit"})
    manager = TaskManager(history_dir=tmp_path / "history", max_workers=1)
    try:
        task = manager.submit(
            kb_dir,
            [
                SavePage("concepts/first", "first completed", first_version),
                SavePage("concepts/second", "second completed", second_version),
            ],
        )
        result = manager.wait(task, timeout=30)
        assert result.state == "partial" and result.succeeded == 1 and result.failed == 1
        publish_pages(
            kb_dir,
            {
                "concepts/first.md": b"manual edit after successful unit",
                "concepts/second.md": b"second original",
            },
        )
        preview = preview_retry(manager, task)
        assert preview.indices == (1,) and preview.allowed
        assert str(first) in preview.retained
        retried = retry_task(manager, preview)
        assert retried != task
        assert manager.wait(retried, timeout=30).succeeded == 1
        assert manager.get(retried).retry_of == task
        assert first.read_text() == "manual edit after successful unit"
        assert second.read_text() == "second completed"
        assert manager.get(task).state == "partial"
    finally:
        manager.shutdown(stop=True)
        assert manager.join(30)


def test_retry_and_cleanup_refuse_active_task_and_unreadable_master(kb_dir, tmp_path):
    from ultrakb.locks import kb_ingest_lock
    from ultrakb.storage.database import StorageFormatError, database_path

    publish_pages(kb_dir, {"concepts/note.md": b"old"})
    version = read_page(kb_dir, "concepts/note").version
    manager = TaskManager(history_dir=tmp_path / "history")
    try:
        with kb_ingest_lock(kb_dir / ".ultrakb"):
            task = manager.submit(kb_dir, [SavePage("concepts/note", "new", version)])
            with pytest.raises(ValueError):
                preview_retry(manager, task)
            with pytest.raises(ValueError):
                manager.clear_history([task])
            manager.stop(task)
        manager.wait(task, timeout=30)
        database_path(kb_dir).write_bytes(b"unsupported-master")
        with pytest.raises(StorageFormatError):
            preview_retry(manager, task)
    finally:
        manager.shutdown(stop=True)
        assert manager.join(30)


def test_history_cleanup_removes_only_terminal_summary_and_receipts(kb_dir, tmp_path):
    page = kb_dir / "wiki/concepts/note.md"
    publish_pages(kb_dir, {"concepts/note.md": b"old"})
    version = read_page(kb_dir, "concepts/note").version
    history = tmp_path / "history"
    manager = TaskManager(history_dir=history)
    try:
        task = manager.submit(kb_dir, [SavePage("concepts/note", "retained artifact", version)])
        assert manager.wait(task, timeout=30).succeeded == 1
        manager.clear_history([task])
        assert not manager.tasks()
        assert not (history / f"{task}.json").exists()
        assert not (history / "units" / task).exists()
        assert page.read_text() == "retained artifact"
    finally:
        manager.shutdown(stop=True)
        assert manager.join(30)
    restarted = TaskManager(history_dir=history)
    try:
        assert not restarted.tasks()
    finally:
        restarted.shutdown()
        assert restarted.join(30)
