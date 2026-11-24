"""Fresh KB setup, real document import and questions share usable capacity and readers."""

import pytest
from error_transport import ErrorTransport


@pytest.fixture
def room_document(tmp_path):
    import pymupdf

    path = tmp_path / "rooms.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text(
            (72, 72),
            "The indoor room permits quiet reading.\nThe garden room is closed.",
        )
        pdf.save(path)
    return path


@pytest.mark.integration
@pytest.mark.parametrize("operation", ["import", "question"])
def test_fresh_kb_blocks_model_work_without_capacity(
    tmp_path, monkeypatch, room_document, operation
):
    from ultrakb import config
    from ultrakb.application.knowledge_bases import get_kb_list, initialize_kb
    from ultrakb.application.model_connections import read_connection_state
    from ultrakb.runtime.requests import ContinueConversation, ImportFile
    from ultrakb.runtime.tasks import TaskManager

    for key in (
        "LLM_API_KEY",
        "OPENAI_API_KEY",
        "DEEPSEEK_API_KEY",
        "OPENAI_API_BASE",
        "OPENAI_BASE_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(config, "GLOBAL_CONFIG_DIR", tmp_path / "profile")
    monkeypatch.setattr(config, "GLOBAL_CONFIG_PATH", tmp_path / "profile/global.yaml")
    kb = tmp_path / "kb"
    original = room_document.read_bytes()
    with ErrorTransport(status=401) as service:
        initialize_kb(
            kb,
            model="deepseek/deepseek-flash",
            api_key="offline-capacity-key",
            openai_api_base=service.url,
            seed_environment=False,
        )
        config.update_validation_mode("strict", kb_dir=kb)
        assert config.load_config(kb / ".ultrakb/config.yaml").get("model_capacity") is None
        state = read_connection_state(kb)
        assert state.state == "unverified"
        request = (
            ImportFile(str(room_document))
            if operation == "import"
            else ContinueConversation("Which room permits quiet reading?")
        )
        manager = TaskManager(history_dir=tmp_path / "tasks", max_workers=1)
        try:
            task_id = manager.submit(kb, [request], require_verified_connection=True)
            task = manager.wait(task_id, timeout=20)
            assert task.state == "blocked" and task.processes_reaped
            assert task.succeeded == 0 and task.results[0].turn_count == 0
            assert task.results[0].unfinished == ("connection_setup",)
            if operation == "import":
                assert task.model_usage["current"]["actual_sends"] == 0
            else:
                assert task.model_usage is None
            from native_usage_fixtures import read_requests

            assert read_requests(kb) == []
            assert service.requests == []
            documents = get_kb_list(kb)["documents"]
            if operation == "import":
                assert len(documents) == 1
                assert (
                    documents[0]["units"][0]["unit_id"] == task.results[0].import_units[0].unit_id
                )
                assert documents[0]["units"][0]["knowledge_revision_id"] is None
            else:
                assert documents == []
            assert list((kb / ".ultrakb/chats").glob("*.json")) == []
            assert room_document.read_bytes() == original
        finally:
            manager.shutdown(stop=True)
            assert manager.join(15)
