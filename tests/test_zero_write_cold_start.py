"""Zero-write cold-start hygiene, lazy SDK import, citations, focus, and draft probe tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from error_transport import ErrorTransport
from fastapi.testclient import TestClient

import ultrakb
from ultrakb import config
from ultrakb.api import create_app
from ultrakb.application.conversations import AnswerResult, ConversationView
from ultrakb.application.document_actions import DocumentIdentity
from ultrakb.application.knowledge_bases import initialize_kb
from ultrakb.config import register_kb_alias
from ultrakb.runtime.input_store import InputStore
from ultrakb.runtime.tasks import TaskManager

_REPO_ROOT = str(Path(ultrakb.__file__).resolve().parent.parent)


def _list_tree(root: Path) -> list[str]:
    if not root.exists():
        return []
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def _events_from_sse(raw: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    event_name: str | None = None
    data_lines: list[str] = []
    for line in raw.splitlines():
        if line.startswith("event:"):
            event_name = line.removeprefix("event:").strip()
        elif line.startswith("data:"):
            data_lines.append(line.removeprefix("data:").strip())
        elif not line.strip() and event_name is not None:
            events.append(
                {
                    "event": event_name,
                    "data": json.loads("\n".join(data_lines)) if data_lines else {},
                }
            )
            event_name = None
            data_lines = []
    return events


@pytest.mark.integration
def test_daemon_cold_start_zero_disk_writes_in_isolated_environment(tmp_path: Path) -> None:
    """Real cold start + read-only API calls + graceful shutdown leaves ZERO files/dirs."""
    isolated_home = tmp_path / "home"
    isolated_xdg_config = tmp_path / "xdg-config"
    isolated_xdg_state = tmp_path / "xdg-state"
    isolated_xdg_cache = tmp_path / "xdg-cache"
    isolated_tmp = tmp_path / "tmpdir"
    for directory in (
        isolated_home,
        isolated_xdg_config,
        isolated_xdg_state,
        isolated_xdg_cache,
        isolated_tmp,
    ):
        directory.mkdir()

    handshake_file = isolated_tmp / "handshake.json"
    token = "zero-write-cold-start-token-0123456789"
    clean_env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": _REPO_ROOT,
        "HOME": str(isolated_home),
        "XDG_CONFIG_HOME": str(isolated_xdg_config),
        "XDG_STATE_HOME": str(isolated_xdg_state),
        "XDG_CACHE_HOME": str(isolated_xdg_cache),
        "TMPDIR": str(isolated_tmp),
        "ULTRAKB_API_TOKEN": token,
    }
    if "VIRTUAL_ENV" in os.environ:
        clean_env["VIRTUAL_ENV"] = os.environ["VIRTUAL_ENV"]

    start_ts = time.monotonic()
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "ultrakb.daemon",
            "--host",
            "127.0.0.1",
            "--port",
            "0",
            "--handshake-file",
            str(handshake_file),
            "--parent-pid",
            str(os.getpid()),
        ],
        cwd=str(isolated_tmp),
        env=clean_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 15.0
        while not handshake_file.exists() and time.monotonic() < deadline:
            if proc.poll() is not None:
                _, stderr = proc.communicate(timeout=2)
                pytest.fail(f"Daemon exited early ({proc.returncode}): {stderr}")
            time.sleep(0.02)
        assert handshake_file.exists(), "Handshake file was not created before timeout"

        handshake = json.loads(handshake_file.read_text(encoding="utf-8"))
        base_url = f"http://127.0.0.1:{handshake['port']}"
        headers = {"Authorization": f"Bearer {token}"}

        with httpx.Client(timeout=5.0) as client:
            health = client.get(f"{base_url}/api/v1/health")
            assert health.status_code == 200
            assert health.json()["status"] == "ok"
            cold_ms = (time.monotonic() - start_ts) * 1000.0
            assert cold_ms < 10_000.0

            kbs = client.get(f"{base_url}/api/v1/kbs", headers=headers)
            assert kbs.status_code == 200
            kbs_body = kbs.json()
            assert kbs_body["knowledge_bases"] == []
            assert kbs_body["root"] == str((isolated_home / "Documents" / "UltraKB").resolve())

            cfg_resp = client.get(f"{base_url}/api/v1/config", headers=headers)
            assert cfg_resp.status_code == 200
            assert cfg_resp.json()["kb_root"] == str(
                (isolated_home / "Documents" / "UltraKB").resolve()
            )

            conn = client.get(f"{base_url}/api/v1/connections/status", headers=headers)
            assert conn.status_code == 200
            assert conn.json()["state"] == "missing"

            sd = client.post(
                f"{base_url}/api/v1/runtime/shutdown",
                headers=headers,
                json={"mode": "stop"},
            )
            assert sd.status_code == 200

        assert proc.wait(timeout=10.0) == 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5.0)

    # Every isolated directory must contain ZERO residual files or subdirectories.
    assert not handshake_file.exists(), "Handshake file must be unlinked on shutdown"
    for label, directory in (
        ("HOME", isolated_home),
        ("XDG_CONFIG_HOME", isolated_xdg_config),
        ("XDG_STATE_HOME", isolated_xdg_state),
        ("XDG_CACHE_HOME", isolated_xdg_cache),
        ("TMPDIR", isolated_tmp),
    ):
        leftovers = _list_tree(directory)
        assert leftovers == [], f"Unexpected disk artifacts under {label}: {leftovers}"


@pytest.mark.unit
def test_cross_platform_standard_directories_without_mkdir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "fake-home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    for var in (
        "ULTRAKB_CONFIG_DIR",
        "ULTRAKB_STATE_DIR",
        "ULTRAKB_CACHE_DIR",
        "XDG_CONFIG_HOME",
        "XDG_STATE_HOME",
        "XDG_CACHE_HOME",
        "APPDATA",
        "LOCALAPPDATA",
    ):
        monkeypatch.delenv(var, raising=False)

    # Linux with XDG overrides
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xcfg"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xstate"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xcache"))
    assert config.default_config_dir() == (tmp_path / "xcfg" / "ultrakb").resolve()
    assert config.state_dir() == (tmp_path / "xstate" / "ultrakb").resolve()
    assert config.cache_dir() == (tmp_path / "xcache" / "ultrakb").resolve()
    assert config.runtime_dir() == (tmp_path / "xstate" / "ultrakb" / "runtime").resolve()

    # ULTRAKB_CONFIG_DIR override takes precedence on every platform
    monkeypatch.setenv("ULTRAKB_CONFIG_DIR", str(tmp_path / "override-cfg"))
    assert config.default_config_dir() == (tmp_path / "override-cfg").resolve()
    monkeypatch.delenv("ULTRAKB_CONFIG_DIR")

    # macOS
    monkeypatch.setattr(sys, "platform", "darwin")
    assert (
        config.default_config_dir()
        == (fake_home / "Library" / "Application Support" / "UltraKB").resolve()
    )
    assert (
        config.state_dir() == (fake_home / "Library" / "Application Support" / "UltraKB").resolve()
    )
    assert config.cache_dir() == (fake_home / "Library" / "Caches" / "UltraKB").resolve()

    # Windows
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert config.default_config_dir() == (tmp_path / "roaming" / "UltraKB").resolve()
    assert config.state_dir() == (tmp_path / "local" / "UltraKB").resolve()
    assert config.cache_dir() == (tmp_path / "local" / "UltraKB" / "Cache").resolve()

    # None of these resolvers may create directories on disk
    assert _list_tree(tmp_path) == []


@pytest.mark.unit
def test_lifecycle_uses_state_dir_and_never_touches_home_dot_ultrakb(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ultrakb import lifecycle

    fake_home = tmp_path / "home"
    fake_state = tmp_path / "state"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setenv("ULTRAKB_STATE_DIR", str(fake_state))

    kb = tmp_path / "sample-kb"
    lock_path, json_path = lifecycle._paths(kb.resolve())
    assert lock_path.parent == (fake_state / "kb-lifecycle").resolve()
    assert json_path.parent == (fake_state / "kb-lifecycle").resolve()
    assert lifecycle.read_state(kb).status == "active"
    assert not (fake_home / ".ultrakb").exists()
    assert not fake_state.exists()


@pytest.mark.unit
def test_task_manager_and_input_store_strictly_lazy(tmp_path: Path) -> None:
    store_dir = tmp_path / "lazy-inputs"
    store = InputStore(store_dir)
    assert store.initialized is False
    assert not store_dir.exists()
    store.cleanup()
    assert not store_dir.exists()

    history_dir = tmp_path / "lazy-tasks"
    tm = TaskManager(history_dir=history_dir, max_workers=1)
    try:
        assert tm.tasks() == ()
        assert not history_dir.exists()
    finally:
        tm.shutdown(stop=True)
        assert tm.join(timeout=5.0)
    assert not history_dir.exists()


@pytest.mark.integration
def test_sidecar_import_defers_litellm_agents_and_parser_imports() -> None:
    env = {**os.environ, "PYTHONPATH": _REPO_ROOT}
    code = (
        "import sys, ultrakb.config_registry; "
        "assert 'ultrakb.parsing' not in sys.modules, 'config_registry imported ultrakb.parsing'; "
        "assert 'pymupdf' not in sys.modules, 'config_registry imported pymupdf'; "
        "assert 'httpx' not in sys.modules, 'config_registry imported httpx'; "
        "import ultrakb.daemon; "
        "assert 'litellm' not in sys.modules, 'daemon imported litellm eagerly'; "
        "assert 'agents' not in sys.modules, 'daemon imported agents eagerly'; "
        "print('OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "OK"


@pytest.mark.integration
def test_chat_citations_snapshot_in_json_sse_and_session_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    global_dir = tmp_path / "global"
    monkeypatch.setattr(config, "GLOBAL_CONFIG_DIR", global_dir)
    monkeypatch.setattr(config, "GLOBAL_CONFIG_PATH", global_dir / "global.yaml")
    monkeypatch.delenv("ULTRAKB_API_TOKEN", raising=False)
    kb_dir = tmp_path / "kbs" / "cite-kb"
    initialize_kb(kb_dir, seed_environment=False)
    register_kb_alias("cite-kb", kb_dir)

    sample_snapshot = {
        "version": 1,
        "references": [
            {
                "target": "sources/paper.md",
                "path": "sources/paper.md",
                "kind": "source",
                "identity": "src_001",
                "name": "paper.pdf",
                "source_revision_id": "srev_001",
                "unit_id": "unit_001",
                "view_id": "legacy",
                "knowledge_revision_id": "krev_001",
                "stored_path": "wiki/sources/paper.md",
                "stored_root": "wiki",
                "digest": "deadbeef" * 8,
                "returned": True,
                "locations": [{"pages": [1, 2]}],
                "storage_identity": {"kb_id": "kb_123", "generation": "gen_1"},
                "publication_id": "pub_001",
            }
        ],
    }

    async def fake_continue(root: Path, message: str, **kwargs: Any) -> AnswerResult:
        return AnswerResult(
            status="completed",
            answer="Grounded answer referencing [paper](sources/paper.md).",
            session_id=kwargs.get("session_id") or kwargs.get("new_session_id") or "sess_1",
            turn_count=1,
            answer_outcome="answered",
            citations=sample_snapshot,
        )

    class _FakeAnswer:
        trace: tuple[dict[str, Any], ...] = ()
        citations = sample_snapshot

    def fake_read_conversation(root: Path, session_id: str, **kwargs: Any) -> ConversationView:
        return ConversationView(
            id=session_id,
            title="Citation test",
            model="gpt-5.4",
            language="en",
            turns=(("What does paper say?", "Grounded answer."),),
            version="v1",
            answer_outcomes=("answered",),
            answers=(_FakeAnswer(),),
            total_turns=1,
        )

    monkeypatch.setattr("ultrakb.application.conversations.continue_conversation", fake_continue)
    monkeypatch.setattr(
        "ultrakb.application.conversations.read_conversation", fake_read_conversation
    )

    app = create_app(task_history_dir=tmp_path / "runtime-tasks")
    with TestClient(app) as client:
        # 1. Non-streaming ChatResponse includes citations
        resp = client.post(
            "/api/v1/chat",
            json={"kb": "cite-kb", "message": "What does paper say?", "stream": False},
        )
        assert resp.status_code == 200, resp.text
        cites = resp.json()["citations"]
        assert len(cites) == 1
        assert cites[0]["target"] == "sources/paper.md"
        assert cites[0]["publication_id"] == "pub_001"
        assert cites[0]["storage_identity"] == {"kb_id": "kb_123", "generation": "gen_1"}
        assert cites[0]["view_id"] == "legacy"
        assert cites[0]["digest"] == "deadbeef" * 8
        assert cites[0]["returned"] is True
        assert cites[0]["locations"] == [{"pages": [1, 2]}]

        # 2. Streaming SSE final event includes citations
        stream_resp = client.post(
            "/api/v1/chat",
            json={"kb": "cite-kb", "message": "Stream it", "stream": True},
        )
        assert stream_resp.status_code == 200
        events = _events_from_sse(stream_resp.text)
        final_ev = next(ev for ev in events if ev["event"] == "final")
        assert len(final_ev["data"]["citations"]) == 1
        assert final_ev["data"]["citations"][0]["publication_id"] == "pub_001"
        assert final_ev["data"]["citations"][0]["returned"] is True

        # 3. ChatSessionLoadResponse includes per-turn citations
        load_resp = client.post(
            "/api/v1/chat/sessions/load",
            json={"kb": "cite-kb", "session_id": "sess_1"},
        )
        assert load_resp.status_code == 200, load_resp.text
        loaded_cites = load_resp.json()["citations"]
        assert len(loaded_cites) == 1
        assert len(loaded_cites[0]) == 1
        assert loaded_cites[0][0]["target"] == "sources/paper.md"
        assert loaded_cites[0][0]["storage_identity"] == {"kb_id": "kb_123", "generation": "gen_1"}


@pytest.mark.integration
def test_chat_focus_passthrough_and_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    global_dir = tmp_path / "global"
    monkeypatch.setattr(config, "GLOBAL_CONFIG_DIR", global_dir)
    monkeypatch.setattr(config, "GLOBAL_CONFIG_PATH", global_dir / "global.yaml")
    monkeypatch.delenv("ULTRAKB_API_TOKEN", raising=False)
    kb_dir = tmp_path / "kbs" / "focus-kb"
    initialize_kb(kb_dir, seed_environment=False)
    register_kb_alias("focus-kb", kb_dir)

    received_focus: list[tuple[DocumentIdentity, ...]] = []

    async def fake_continue(root: Path, message: str, **kwargs: Any) -> AnswerResult:
        received_focus.append(kwargs.get("focus", ()))
        return AnswerResult(
            status="completed",
            answer="Focused answer",
            session_id=kwargs.get("session_id") or kwargs.get("new_session_id") or "sess_f",
            turn_count=1,
        )

    monkeypatch.setattr("ultrakb.application.conversations.continue_conversation", fake_continue)
    app = create_app(task_history_dir=tmp_path / "runtime-tasks")

    with TestClient(app) as client:
        # Structured dict focus (non-stream)
        r1 = client.post(
            "/api/v1/chat",
            json={
                "kb": "focus-kb",
                "message": "Check doc",
                "stream": False,
                "focus": {"kind": "source", "value": "src-alpha"},
            },
        )
        assert r1.status_code == 200, r1.text

        # Multi-doc dict focus (stream)
        r2 = client.post(
            "/api/v1/chat",
            json={
                "kb": "focus-kb",
                "message": "Compare docs",
                "stream": True,
                "focus": {
                    "documents": [
                        {"kind": "source", "value": "src-alpha"},
                        {"kind": "legacy", "value": "deadbeef"},
                    ]
                },
            },
        )
        assert r2.status_code == 200, r2.text

        # String focus shorthand
        r3 = client.post(
            "/api/v1/chat",
            json={
                "kb": "focus-kb",
                "message": "Single string focus",
                "stream": False,
                "focus": "legacy:cafebabe",
            },
        )
        assert r3.status_code == 200, r3.text

        # Frontend ChatFocusPayload: document with source_id + hash
        r4 = client.post(
            "/api/v1/chat",
            json={
                "kb": "focus-kb",
                "message": "Frontend doc focus",
                "stream": False,
                "focus": {
                    "kind": "document",
                    "id": "src-beta",
                    "label": "Beta.pdf",
                    "source_id": "src-beta",
                    "hash": "hash-beta",
                },
            },
        )
        assert r4.status_code == 200, r4.text

        # Frontend ChatFocusPayload: legacy document without source_id
        r5 = client.post(
            "/api/v1/chat",
            json={
                "kb": "focus-kb",
                "message": "Frontend legacy doc focus",
                "stream": False,
                "focus": {
                    "kind": "document",
                    "id": "hash-legacy-only",
                    "label": "Legacy.md",
                    "source_id": None,
                    "hash": "hash-legacy-only",
                },
            },
        )
        assert r5.status_code == 200, r5.text

        # Frontend ChatFocusPayload: wiki page focus must NOT trigger 400
        r6 = client.post(
            "/api/v1/chat",
            json={
                "kb": "focus-kb",
                "message": "Frontend wiki focus",
                "stream": False,
                "focus": {
                    "kind": "wiki",
                    "id": "concepts/kv-cache",
                    "label": "concepts/kv-cache",
                    "path": "concepts/kv-cache",
                },
            },
        )
        assert r6.status_code == 200, r6.text

        # Invalid focus rejected with 400
        r_bad = client.post(
            "/api/v1/chat",
            json={
                "kb": "focus-kb",
                "message": "Bad focus",
                "stream": False,
                "focus": {"kind": "unknown_kind", "value": "x"},
            },
        )
        assert r_bad.status_code == 400

    assert received_focus == [
        (DocumentIdentity("source", "src-alpha"),),
        (DocumentIdentity("source", "src-alpha"), DocumentIdentity("legacy", "deadbeef")),
        (DocumentIdentity("legacy", "cafebabe"),),
        (DocumentIdentity("source", "src-beta"),),
        (DocumentIdentity("legacy", "hash-legacy-only"),),
        (),
    ]


@pytest.mark.integration
def test_connections_test_unsaved_draft_fields_without_disk_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty_global = tmp_path / "untouched-global"
    monkeypatch.setattr(config, "GLOBAL_CONFIG_DIR", empty_global)
    monkeypatch.setattr(config, "GLOBAL_CONFIG_PATH", empty_global / "global.yaml")
    monkeypatch.delenv("ULTRAKB_API_TOKEN", raising=False)
    for var in ("LLM_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_BASE"):
        monkeypatch.delenv(var, raising=False)

    app = create_app(task_history_dir=tmp_path / "runtime-tasks")
    with TestClient(app) as client:
        # Missing model draft fails cleanly before network or disk
        missing_resp = client.post(
            "/api/v1/connections/test",
            json={"model": "", "api_key": "sk-draft-secret"},
        )
        assert missing_resp.status_code == 200
        assert missing_resp.json()["state"] == "missing"
        assert "sk-draft-secret" not in missing_resp.text

        # Draft credentials hit the draft api_base + model and redact secrets
        with ErrorTransport(
            status=401, body={"error": {"message": "bad key sk-draft-secret-999"}}
        ) as service:
            probe_resp = client.post(
                "/api/v1/connections/test",
                json={
                    "model": "openai/gpt-4o-mini",
                    "api_key": "sk-draft-secret-999",
                    "api_base": service.url,
                    "timeout": 5.0,
                },
            )
            assert probe_resp.status_code == 200, probe_resp.text
            body = probe_resp.json()
            assert body["state"] == "failed"
            assert body["code"] == "authentication"
            assert body["model"] == "openai/gpt-4o-mini"
            assert body["sources"]["model"] == "draft"
            assert body["sources"]["api_key"] == "draft"
            assert body["sources"]["openai_api_base"] == "draft"
            assert "sk-draft-secret-999" not in probe_resp.text
            assert len(service.requests) == 1
            assert service.requests[0]["json"]["model"] == "gpt-4o-mini"

    # Unsaved draft probe must leave global config dir completely untouched
    assert not empty_global.exists()
