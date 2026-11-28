"""Tests for DOCX Studio templates, OOXML rendering, preview, and FastAPI routes."""

from __future__ import annotations

import io
import json
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event

import pytest
from fastapi.testclient import TestClient
from processing_fixtures import publish_processed_source

from ultrakb.api import create_app
from ultrakb.docx_studio.templates import (
    BUILTIN_TEMPLATE_ID,
    build_builtin_template_bytes,
    inspect_docx_template,
    render_docx_from_template,
    render_docx_preview_html,
)
from ultrakb.locks import atomic_write_text, kb_ingest_lock

pytest_plugins = ("processing_fixtures",)


def _build_placeholder_docx() -> bytes:
    """Create a minimal .docx template containing {{placeholders}} split across XML runs."""
    base = build_builtin_template_bytes()
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(base), "r") as zin:
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "word/document.xml":
                    data = (
                        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                        "<w:body>"
                        '<w:p><w:pPr><w:pStyle w:val="Title"/></w:pPr>'
                        "<w:r><w:t>{{</w:t></w:r><w:r><w:t>report_title</w:t></w:r><w:r><w:t>}}</w:t></w:r>"
                        "</w:p>"
                        "<w:p><w:r><w:t>核心结论：{{executive_summary}}</w:t></w:r></w:p>"
                        "<w:sectPr/>"
                        "</w:body></w:document>"
                    ).encode("utf-8")
                zout.writestr(item, data)
    return out.getvalue()


def test_docx_inspect_and_render_placeholder_and_outline_modes() -> None:
    """Both placeholder-based and style-outline templates render valid .docx and HTML preview."""
    # Mode A: placeholder template (including fragmented XML runs)
    ph_bytes = _build_placeholder_docx()
    inspected = inspect_docx_template(ph_bytes)
    assert inspected["mode"] == "placeholder"
    assert inspected["placeholders"] == ["report_title", "executive_summary"]

    rendered_ph = render_docx_from_template(
        ph_bytes,
        {
            "placeholders": {
                "report_title": "2026 研究综述",
                "executive_summary": "跨学科验证表明方案有效。",
            },
            "sections": [
                {
                    "heading": "一、关键发现",
                    "level": 1,
                    "paragraphs": ["详细分析结论。"],
                    "bullets": ["要点 A", "要点 B"],
                    "table": {"headers": ["指标", "数值"], "rows": [["准确率", "96%"]]},
                }
            ],
        },
    )
    html_ph = render_docx_preview_html(rendered_ph)
    assert "2026 研究综述" in html_ph
    assert "跨学科验证表明方案有效。" in html_ph
    assert "一、关键发现" in html_ph
    assert "96%" in html_ph

    # Mode B: built-in style outline template
    builtin = build_builtin_template_bytes()
    rendered_builtin = render_docx_from_template(
        builtin,
        {
            "title": "专题评估报告",
            "subtitle": "基于知识库资料自动整理",
            "sections": [
                {"heading": "一、背景概述", "level": 1, "paragraphs": ["这是正文内容。"]},
            ],
        },
    )
    html_builtin = render_docx_preview_html(rendered_builtin)
    assert "专题评估报告" in html_builtin
    assert "一、背景概述" in html_builtin
    assert "这是正文内容。" in html_builtin


def test_docx_inspection_and_rendering_enforce_expanded_size(monkeypatch):
    from ultrakb.docx_studio import templates

    template = _build_placeholder_docx()
    inspected = inspect_docx_template(template)
    with zipfile.ZipFile(io.BytesIO(template)) as archive:
        expanded = sum(member.file_size for member in archive.infolist())
    monkeypatch.setattr(templates, "MAX_TEMPLATE_EXPANDED_BYTES", expanded - 1, raising=False)

    with pytest.raises(ValueError, match="解包"):
        inspect_docx_template(template)
    with pytest.raises(ValueError, match="解包"):
        render_docx_from_template(template, {}, inspected=inspected)


def test_docx_template_requires_a_word_body_even_with_previous_inspection():
    template = build_builtin_template_bytes()
    inspected = inspect_docx_template(template)
    invalid = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(template)) as source, zipfile.ZipFile(invalid, "w") as target:
        for name in source.namelist():
            target.writestr(
                name,
                b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>'
                if name == "word/document.xml"
                else source.read(name),
            )
    with pytest.raises(ValueError, match="正文"):
        inspect_docx_template(invalid.getvalue())
    with pytest.raises(ValueError, match="正文"):
        render_docx_from_template(invalid.getvalue(), {}, inspected=inspected)


@pytest.mark.parametrize(
    ("part", "replacement"),
    [
        ("[Content_Types].xml", None),
        ("_rels/.rels", None),
        ("_rels/.rels", (b'Target="word/document.xml"', b'Target="word/missing.xml"')),
        ("[Content_Types].xml", (b"document.main+xml", b"unknown.main+xml")),
    ],
)
def test_docx_upload_validates_the_package_before_replacing_a_template(
    kb_dir, monkeypatch, part, replacement
):
    monkeypatch.setenv("ULTRAKB_KB_ROOT", str(kb_dir.parent))
    valid = _build_placeholder_docx()
    invalid = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(valid)) as source, zipfile.ZipFile(invalid, "w") as target:
        for name in source.namelist():
            content = source.read(name)
            if name == part:
                if replacement is None:
                    continue
                content = content.replace(*replacement)
            target.writestr(name, content)

    with TestClient(create_app()) as client:
        form = {"kb": kb_dir.name, "template_id": "annual", "name": "Accepted template"}
        original = client.post(
            "/api/v1/docx/templates", data=form, files={"file": ("annual.docx", valid)}
        )
        assert original.status_code == 200, original.text
        rejected = client.post(
            "/api/v1/docx/templates",
            data={**form, "name": "Invalid replacement"},
            files={"file": ("broken.docx", invalid.getvalue())},
        )
        assert rejected.status_code == 400, rejected.text
        templates = client.get("/api/v1/docx/templates", params={"kb": kb_dir.name})
        assert [t for t in templates.json()["templates"] if t["id"] == "annual"] == [
            original.json()["template"]
        ]


def test_docx_api_upload_template_generate_preview_and_download(
    kb_dir: Path, processing_only, monkeypatch
) -> None:
    """End-to-end API flow: upload .docx template -> generate doc from KB -> preview -> download."""
    raw_doc = kb_dir / "raw" / "study.md"
    with kb_ingest_lock(kb_dir / ".ultrakb"):
        atomic_write_text(raw_doc, "# Renewable Grid Study\n\n储能系统可将尖峰负荷降低 34%。")
    retained = processing_only(raw_doc)
    publish_processed_source(kb_dir, retained.source_id)

    fake_json = json.dumps(
        {
            "title": "储能调峰评估报告",
            "subtitle": "依据知识库资料整理",
            "placeholders": {
                "report_title": "储能调峰评估报告",
                "executive_summary": "储能系统可将尖峰负荷降低 34%。",
            },
            "sections": [
                {
                    "heading": "一、核心发现",
                    "level": 1,
                    "paragraphs": ["储能配置在电网尖峰时段可降低 34% 峰值负荷。"],
                    "bullets": ["降低尖峰负荷 34%"],
                    "table": {"headers": ["指标", "结果"], "rows": [["削峰比例", "34%"]]},
                }
            ],
        },
        ensure_ascii=False,
    )

    async def _fake_acompletion(**_kwargs):
        assert "储能系统可将尖峰负荷降低 34%。" in _kwargs["messages"][1]["content"]
        return _completion(json.loads(fake_json))

    monkeypatch.setenv("ULTRAKB_KB_ROOT", str(kb_dir.parent))
    monkeypatch.setenv("OPENAI_API_KEY", "test-docx-credential")
    monkeypatch.setattr("litellm.acompletion", _fake_acompletion)

    app = create_app()
    client = TestClient(app)

    # 1. Default built-in template is always available
    res_list = client.get("/api/v1/docx/templates", params={"kb": kb_dir.name})
    assert res_list.status_code == 200
    assert res_list.json()["templates"][0]["id"] == BUILTIN_TEMPLATE_ID

    # 2. Upload custom .docx template
    res_up = client.post(
        "/api/v1/docx/templates",
        data={"kb": kb_dir.name, "name": "季度评估模板"},
        files={
            "file": (
                "quarterly.docx",
                _build_placeholder_docx(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert res_up.status_code == 200
    tpl = res_up.json()["template"]
    assert tpl["name"] == "季度评估模板"
    assert tpl["placeholders"] == ["report_title", "executive_summary"]

    # 3. Generate document using the uploaded template
    res_gen = client.post(
        "/api/v1/docx/generate",
        json={
            "kb": kb_dir.name,
            "name": "grid-report",
            "intent": "生成一份关于储能削峰效果的评估报告",
            "template_id": tpl["id"],
            "replace": True,
        },
    )
    assert res_gen.status_code == 200, res_gen.text
    doc_meta = res_gen.json()["document"]
    assert doc_meta["name"] == "grid-report"
    assert "34%" in doc_meta["preview_html"]

    # 4. Preview & Download endpoints
    res_prev = client.get("/api/v1/docx/documents/grid-report/preview", params={"kb": kb_dir.name})
    assert res_prev.status_code == 200
    assert "储能调峰评估报告" in res_prev.json()["preview_html"]

    res_dl = client.get("/api/v1/docx/documents/grid-report/download", params={"kb": kb_dir.name})
    assert res_dl.status_code == 200
    assert res_dl.headers["content-type"].endswith(".wordprocessingml.document")
    assert res_dl.headers["content-disposition"] == 'attachment; filename="grid-report.docx"'
    with zipfile.ZipFile(io.BytesIO(res_dl.content)) as package:
        assert "储能调峰评估报告" in package.read("word/document.xml").decode("utf-8")
    # The committed preview remains available with the physical copy missing.
    (kb_dir / doc_meta["path"]).unlink(missing_ok=True)
    assert (
        client.get(
            "/api/v1/docx/documents/grid-report/download", params={"kb": kb_dir.name}
        ).content
        == res_dl.content
    )

    # 5. Delete custom template (built-in cannot be deleted)
    res_del_builtin = client.delete(
        f"/api/v1/docx/templates/{BUILTIN_TEMPLATE_ID}", params={"kb": kb_dir.name}
    )
    assert res_del_builtin.status_code == 400
    res_del = client.delete(f"/api/v1/docx/templates/{tpl['id']}", params={"kb": kb_dir.name})
    assert res_del.status_code == 200


def _studio_kb(tmp_path, monkeypatch) -> Path:
    from verification_data import publish_pages

    from ultrakb.application.knowledge_bases import initialize_kb
    from ultrakb.config import save_config

    root = tmp_path / "kb"
    initialize_kb(root, seed_environment=False)
    save_config(
        root / ".ultrakb/config.yaml",
        {
            "model": "gpt-4o-mini",
            "model_capacity": {"max_input_tokens": 65536, "tokenizer_model": "gpt-4o-mini"},
        },
    )
    publish_pages(root, {"concepts/topic.md": "# 测试资料\n\n文档主题。".encode()})
    monkeypatch.setenv("OPENAI_API_KEY", "test-docx-credential")
    monkeypatch.setenv("ULTRAKB_KB_ROOT", str(tmp_path))
    monkeypatch.delenv("ULTRAKB_API_TOKEN", raising=False)
    return root


def _completion(payload):
    from litellm import ModelResponse

    return ModelResponse(
        model="gpt-4o-mini",
        choices=[{"message": {"role": "assistant", "content": json.dumps(payload)}}],
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("size_known", [True, False])
async def test_docx_upload_checks_size_before_unbounded_read(tmp_path, monkeypatch, size_known):
    from fastapi import HTTPException, UploadFile

    from ultrakb.api_docx_router import docx_upload_template_endpoint

    root = _studio_kb(tmp_path, monkeypatch)
    monkeypatch.setattr("ultrakb.api_docx_router.MAX_TEMPLATE_BYTES", 8)
    reads = []

    class ObservedUpload(UploadFile):
        async def read(self, size: int = -1) -> bytes:
            reads.append(size)
            return await super().read(size)

    payload = b"oversized template"
    file = ObservedUpload(
        io.BytesIO(payload), size=len(payload) if size_known else None, filename="report.docx"
    )
    try:
        with pytest.raises(HTTPException) as exc:
            await docx_upload_template_endpoint(kb=root.name, name="", template_id="", file=file)
        assert exc.value.status_code == 413
        assert reads == ([] if size_known else [9])
    finally:
        await file.close()


@pytest.mark.parametrize("recreate", (False, True))
def test_docx_upload_rejects_a_removed_knowledge_base(tmp_path, monkeypatch, recreate):
    from ultrakb.application import docx_templates
    from ultrakb.application.knowledge_bases import initialize_kb
    from ultrakb.kb_admin import delete_kb

    root = _studio_kb(tmp_path, monkeypatch)
    inspecting, resume = Event(), Event()
    inspect = docx_templates.inspect_docx_template

    def delayed_inspection(raw):
        inspecting.set()
        assert resume.wait(10)
        return inspect(raw)

    monkeypatch.setattr(docx_templates, "inspect_docx_template", delayed_inspection)
    with TestClient(create_app()) as client, ThreadPoolExecutor() as pool:
        upload = pool.submit(
            client.post,
            "/api/v1/docx/templates",
            data={"kb": root.name},
            files={"file": ("report.docx", _build_placeholder_docx())},
        )
        try:
            assert inspecting.wait(5)
            delete_kb(root)
            if recreate:
                initialize_kb(root, seed_environment=False)
        finally:
            resume.set()
        reply = upload.result(timeout=5)
        assert reply.status_code == 409, reply.text
        if recreate:
            listing = client.get("/api/v1/docx/templates", params={"kb": root.name})
            assert [item["id"] for item in listing.json()["templates"]] == [BUILTIN_TEMPLATE_ID]
    assert root.exists() == recreate
    assert not (root / "output/docx/templates/report").exists()


def test_docx_custom_templates_survive_backup_restore(tmp_path, monkeypatch):
    from ultrakb.docx_studio.template_store import (
        list_templates,
        load_template_bytes,
        template_paths,
    )
    from ultrakb.storage.database import open_database
    from ultrakb.storage.maintenance import Maintenance

    root = _studio_kb(tmp_path, monkeypatch)
    word = _build_placeholder_docx()
    legacy_word, legacy_meta = (root / path for path in template_paths("old-report"))
    legacy_word.parent.mkdir(parents=True)
    legacy_word.write_bytes(word)
    legacy_meta.write_text(json.dumps({"id": "old-report", "name": "Older report"}))
    with TestClient(create_app()) as client:
        for template in ("new-report", "deleted-report"):
            uploaded = client.post(
                "/api/v1/docx/templates",
                data={"kb": root.name, "name": "New report", "template_id": template},
                files={"file": ("report.docx", word)},
            )
            assert uploaded.status_code == 200, uploaded.text
        deleted = client.delete("/api/v1/docx/templates/deleted-report", params={"kb": root.name})
        assert deleted.status_code == 200
    # The archive must use CAS when an accepted template lacks projected files.
    for path in template_paths("new-report"):
        (root / path).unlink(missing_ok=True)
    with open_database(root, read_only=True) as db:
        identity = db.identity
    archive, restored = tmp_path / "archive", tmp_path / "restored"
    Maintenance(root, identity).backup(archive)
    Maintenance.restore(archive, restored)
    assert [item["id"] for item in list_templates(restored)] == [
        BUILTIN_TEMPLATE_ID,
        "new-report",
        "old-report",
    ]
    assert load_template_bytes(restored, "new-report")[0] == word
    assert load_template_bytes(restored, "old-report") == (
        word,
        {"id": "old-report", "name": "Older report"},
    )
    with pytest.raises(FileNotFoundError):
        load_template_bytes(restored, "deleted-report")


def test_docx_refuses_a_second_concurrent_nonreplace_publication(tmp_path, monkeypatch):
    root = _studio_kb(tmp_path, monkeypatch)
    waiting = Barrier(2, timeout=10)

    async def model(**kwargs):
        prompt = kwargs["messages"][1]["content"]
        waiting.wait()
        title = "First draft" if "First draft" in prompt else "Second draft"
        return _completion({"title": title})

    monkeypatch.setattr("litellm.acompletion", model)
    with TestClient(create_app()) as client, ThreadPoolExecutor(max_workers=2) as pool:

        def submit(intent):
            return client.post(
                "/api/v1/docx/generate",
                json={"kb": root.name, "name": "report", "intent": intent},
            )

        replies = list(pool.map(submit, ("First draft", "Second draft")))
        assert sorted(reply.status_code for reply in replies) == [200, 409], replies
        saved = next(reply.json()["document"] for reply in replies if reply.status_code == 200)
        preview = client.get("/api/v1/docx/documents/report/preview", params={"kb": root.name})
        download = client.get("/api/v1/docx/documents/report/download", params={"kb": root.name})
        assert preview.json()["title"] == saved["title"]
        assert saved["title"] in render_docx_preview_html(download.content)


def test_docx_generation_lease_prevents_write_after_delete(tmp_path, monkeypatch):
    from ultrakb.kb_admin import delete_kb

    root = _studio_kb(tmp_path, monkeypatch)
    in_model, resume, deletion_waiting = Event(), Event(), Event()

    async def model(**kwargs):
        in_model.set()
        assert resume.wait(10)
        return _completion({"title": "Prepared report"})

    monkeypatch.setattr("litellm.acompletion", model)
    with TestClient(create_app()) as client, ThreadPoolExecutor(max_workers=2) as pool:
        generation = pool.submit(
            client.post,
            "/api/v1/docx/generate",
            json={"kb": root.name, "name": "report", "intent": "编写报告"},
        )
        try:
            assert in_model.wait(5)
            deletion = pool.submit(delete_kb, root, on_wait=deletion_waiting.set)
            assert deletion_waiting.wait(5)
            assert root.exists() and not deletion.done()
        finally:
            resume.set()
        assert generation.result(timeout=5).status_code == 200
        deletion.result(timeout=5)
    assert not root.exists()


def test_docx_invalid_model_shape_is_rejected_before_publication(tmp_path, monkeypatch):
    root = _studio_kb(tmp_path, monkeypatch)

    async def model(**kwargs):
        return _completion({"title": "Invalid", "sections": [{"paragraphs": 42}]})

    monkeypatch.setattr("litellm.acompletion", model)
    with TestClient(create_app()) as client:
        response = client.post(
            "/api/v1/docx/generate",
            json={"kb": root.name, "name": "report", "intent": "编写报告"},
        )
        assert response.status_code == 502, response.text
        assert "结构不合法" in response.json()["detail"]
        assert client.get("/api/v1/docx/documents", params={"kb": root.name}).json() == {
            "documents": []
        }


@pytest.mark.parametrize("summary", (None, "  ", "{{executive_summary}}"))
def test_docx_requires_each_template_placeholder(tmp_path, monkeypatch, summary):
    root = _studio_kb(tmp_path, monkeypatch)

    async def model(**kwargs):
        values = {"report_title": "Test report"}
        if summary is not None:
            values["executive_summary"] = summary
        return _completion({"title": "Test report", "placeholders": values})

    monkeypatch.setattr("litellm.acompletion", model)
    with TestClient(create_app()) as client:
        uploaded = client.post(
            "/api/v1/docx/templates",
            data={"kb": root.name},
            files={"file": ("template.docx", _build_placeholder_docx())},
        )
        assert uploaded.status_code == 200, uploaded.text
        response = client.post(
            "/api/v1/docx/generate",
            json={
                "kb": root.name,
                "name": "report",
                "intent": "Draft",
                "template_id": "template",
            },
        )
        assert response.status_code == 502 and "executive_summary" in response.json()["detail"]
        assert client.get("/api/v1/docx/documents", params={"kb": root.name}).json() == {
            "documents": []
        }
    assert not (root / "output/docx/docs/report").exists()


@pytest.mark.parametrize("old_schema", (False, True))
def test_docx_group_snapshots_and_downloads_preserve_the_preview_revision(
    tmp_path,
    monkeypatch,
    old_schema,
):
    from test_storage_v40_to_v41 import _downgrade

    from ultrakb.storage.artifact_store import ArtifactStore
    from ultrakb.storage.database import open_database
    from ultrakb.storage.maintenance import Maintenance

    root = _studio_kb(tmp_path, monkeypatch)
    with open_database(root, read_only=True) as db:
        identity = db.identity
    store = ArtifactStore(root, identity)

    async def model(**kwargs):
        prompt = kwargs["messages"][1]["content"]
        return _completion({"title": "Second draft" if "Second draft" in prompt else "First draft"})

    monkeypatch.setattr("litellm.acompletion", model)
    with TestClient(create_app()) as client:
        request = {"kb": root.name, "name": "report", "intent": "First draft"}
        preview_path = "/api/v1/docx/documents/report/preview"
        download_path = "/api/v1/docx/documents/report/download"
        params = {"kb": root.name}
        saved = client.post("/api/v1/docx/generate", json=request)
        assert saved.status_code == 200, saved.text
        preview = client.get(preview_path, params=params).json()
        first_epoch = store.epoch()
        original = client.get(download_path, params=params).content
        assert saved.json()["document"]["content_version"] == preview["content_version"]

        replaced = client.post(
            "/api/v1/docx/generate",
            json={**request, "intent": "Second draft", "replace": True},
        )
        assert replaced.status_code == 200, replaced.text
        current_epoch = store.epoch()
        assert current_epoch == first_epoch + 2
        if old_schema:
            _downgrade(root, 42, unit_pages=True)
            with pytest.raises(ValueError, match="atomic group"):
                store.files(epoch=current_epoch - 1)
            archive, restored = tmp_path / "old-archive", tmp_path / "restored"
            Maintenance(root, identity).backup(archive)
            restored_identity = Maintenance.restore(archive, restored)
            with open_database(restored, expected=restored_identity) as db:
                assert not db.needs_upgrade
            assert client.post("/api/v1/kb/open", json=params).json()["upgraded_from"] == 42
        path = preview["path"]
        assert store.read(path, epoch=first_epoch) == original
        assert store.read(path, epoch=current_epoch) != original
        for read in (
            lambda: store.read(path, epoch=current_epoch - 1),
            lambda: store.files(epoch=current_epoch - 1),
        ):
            with pytest.raises(ValueError, match="atomic group"):
                read()
        pinned = client.get(
            download_path, params={**params, "content_version": preview["content_version"]}
        )
        assert pinned.status_code == 200 and pinned.content == original
        latest = client.get(preview_path, params=params).json()
        assert latest["content_version"] != preview["content_version"]
        assert "Second draft" in latest["preview_html"]
        assert "Second draft" in render_docx_preview_html(
            client.get(download_path, params=params).content
        )


def test_docx_legacy_download_rejects_a_changed_file_after_preview(tmp_path, monkeypatch):
    root = _studio_kb(tmp_path, monkeypatch)
    directory = root / "output/docx/docs/report"
    directory.mkdir(parents=True)
    word = directory / "report.docx"
    original = build_builtin_template_bytes()
    word.write_bytes(original)
    (directory / "meta.json").write_text(json.dumps({"name": "report", "preview_html": "Original"}))
    with TestClient(create_app()) as client:
        route, params = "/api/v1/docx/documents/report", {"kb": root.name}
        preview = client.get(route + "/preview", params=params).json()
        params["content_version"] = preview["content_version"]
        assert client.get(route + "/download", params=params).content == original
        word.write_bytes(_build_placeholder_docx())
        assert client.get(route + "/download", params=params).status_code == 409


def test_docx_preview_and_download_keep_previous_revision_if_acceptance_fails(
    tmp_path, monkeypatch
):
    from ultrakb.storage.artifact_store import ArtifactStore

    root = _studio_kb(tmp_path, monkeypatch)

    async def model(**kwargs):
        prompt = kwargs["messages"][1]["content"]
        return _completion({"title": "Second draft" if "Second draft" in prompt else "First draft"})

    monkeypatch.setattr("litellm.acompletion", model)
    with TestClient(create_app()) as client:
        request = {"kb": root.name, "name": "report", "intent": "First draft"}
        saved = client.post("/api/v1/docx/generate", json=request)
        assert saved.status_code == 200, saved.text
        accepted = ArtifactStore._accept

        def fail_metadata(self, db, connection, revision_id, fingerprint, *args, **kwargs):
            if fingerprint[0].endswith("/meta.json"):
                raise RuntimeError("Simulated failure between document and metadata writes")
            return accepted(self, db, connection, revision_id, fingerprint, *args, **kwargs)

        monkeypatch.setattr(ArtifactStore, "_accept", fail_metadata)
        failed = client.post(
            "/api/v1/docx/generate",
            json={**request, "intent": "Second draft", "replace": True},
        )
        assert failed.status_code == 500
        preview = client.get("/api/v1/docx/documents/report/preview", params={"kb": root.name})
        download = client.get("/api/v1/docx/documents/report/download", params={"kb": root.name})
        assert preview.json()["title"] == "First draft"
        assert "First draft" in render_docx_preview_html(download.content)


def test_docx_context_ranks_chinese_evidence_ahead_of_alphabetical_distractors(kb_dir):
    from verification_data import publish_pages

    from ultrakb.application.query_views import resolve_query_views
    from ultrakb.docx_studio.generator import collect_kb_context

    publish_pages(
        kb_dir,
        {
            "concepts/a-noise.md": b"# General background\n\n" * 20,
            "concepts/z-storage.md": "# 储能调峰策略\n\n系统通过电池储能缓解尖峰负荷。".encode(),
        },
    )
    [view] = resolve_query_views(kb_dir).views
    context = collect_kb_context(view, "电池储能与调峰", max_chars=55)
    assert "储能调峰策略" in context
    assert "a-noise" not in context and len(context) <= 55
