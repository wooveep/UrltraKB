import os
import zipfile
from pathlib import Path

import pytest

pytest_plugins = (
    "live_llm",
    "model_service_fixtures",
    "test_layers",
    "compile_work_fixtures",
    "index_stage_fixtures",
    "processing_fixtures",
    "pytester",
)


@pytest.fixture(autouse=True)
def _isolate_offline_application_config(request, tmp_path, monkeypatch):
    """Keep test discovery, credentials and subprocesses out of real user settings."""
    if request.node.get_closest_marker("live") is not None:
        return
    from ultrakb import config

    private = tmp_path / "application-config"
    monkeypatch.setenv("ULTRAKB_CONFIG_DIR", str(private))
    monkeypatch.setattr(config, "GLOBAL_CONFIG_DIR", private)
    monkeypatch.setattr(config, "GLOBAL_CONFIG_PATH", private / "global.yaml")
    monkeypatch.setattr(config, "GLOBAL_CONFIG_LOCK_PATH", private / "global.lock")


@pytest.fixture(autouse=True)
def _reset_extra_headers():
    """Keep the process-wide LLM extra-headers / timeout / parallel-tool-calls
    stashes from leaking across tests."""
    from ultrakb.config import set_extra_headers, set_parallel_tool_calls, set_timeout

    yield
    set_extra_headers({})
    set_timeout(None)
    set_parallel_tool_calls(None, False)


@pytest.fixture
def kb_dir(tmp_path):
    """Create a minimal knowledge base directory structure for testing."""
    # Raw documents
    (tmp_path / "raw").mkdir()

    # Wiki sub-directories
    (tmp_path / "wiki" / "sources" / "images").mkdir(parents=True)
    (tmp_path / "wiki" / "summaries").mkdir(parents=True)
    (tmp_path / "wiki" / "concepts").mkdir(parents=True)
    (tmp_path / "wiki" / "explorations").mkdir(parents=True)
    (tmp_path / "wiki" / "reports").mkdir(parents=True)

    from ultrakb.config import save_config
    from ultrakb.storage.database import create_database
    from ultrakb.storage.knowledge_store import KnowledgeStore

    identity = create_database(tmp_path)
    save_config(
        tmp_path / ".ultrakb/config.yaml",
        {
            "version": "0.1.0",
            "model": "gpt-4o-mini",
            "model_capacity": {"max_input_tokens": 65536, "tokenizer_model": "gpt-4o-mini"},
        },
    )
    store = KnowledgeStore(tmp_path, identity)
    store.publish(store.prepare_revision({}, expected=None))

    return tmp_path


@pytest.fixture
def office_runtime(kb_dir):
    from ultrakb.application.settings import apply_kb_config_patch
    from ultrakb.application.settings_data import KbConfigPatchRequest

    value = os.environ.get("ULTRAKB_TEST_OFFICE_RUNTIME")
    if not value:
        pytest.skip("Real Office integration needs a prepared ULTRAKB_TEST_OFFICE_RUNTIME")
    root = Path(value).resolve()
    apply_kb_config_patch(
        kb_dir,
        KbConfigPatchRequest(kb=str(kb_dir), config={"office_runtime_path": str(root)}),
    )
    return root


@pytest.fixture
def writer_document(tmp_path):
    path = tmp_path / "writer sample.docx"
    parts = {
        "[Content_Types].xml": (
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.'
            'wordprocessingml.document.main+xml"/>'
            "</Types>"
        ),
        "_rels/.rels": (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/officeDocument" '
            'Target="word/document.xml"/>'
            "</Relationships>"
        ),
        "word/document.xml": (
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:rPr><w:rFonts "
            'w:ascii="Source Code Pro" w:eastAsia="Source Han Sans CN"/></w:rPr>'
            "<w:t>First section hello 中文</w:t></w:r></w:p>"
            '<w:p><w:del w:id="1" w:author="Fixture">'
            "<w:r><w:delText>DELETED_MARKER</w:delText></w:r></w:del>"
            '<w:ins w:id="2" w:author="Fixture"><w:r><w:t>INSERTED_MARKER</w:t></w:r></w:ins></w:p>'
            "<w:p><w:r><w:rPr><w:vanish/></w:rPr><w:t>HIDDEN_MARKER</w:t></w:r></w:p>"
            '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
            '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
            '<w:p><w:r><w:rPr><w:rFonts w:ascii="Missing UltraKB Font"/></w:rPr>'
            "<w:t>Last section with fallback font.</w:t></w:r></w:p>"
            '<w:p><w:r><w:rPr><w:rFonts w:eastAsia="Missing CJK Font"/></w:rPr>'
            "<w:t>中文缺失字体</w:t></w:r></w:p>"
            '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/></w:sectPr>'
            "</w:body></w:document>"
        ),
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as package:
        for name, content in parts.items():
            package.writestr(name, content)
    return path


@pytest.fixture
def physical_pdf(tmp_path):
    import pymupdf

    target = tmp_path / "manual.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "First section\nPhysical page one.")
        pdf.new_page()
        last = pdf.new_page()
        last.insert_text((72, 72), "Last section\nPhysical page three.")
        pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 64, 64), False)
        pixmap.clear_with(128)
        last.insert_image(pymupdf.Rect(72, 120, 136, 184), stream=pixmap.tobytes("png"))
        pdf.set_page_labels([{"startpage": 0, "style": "r", "firstpagenum": 1}])
        pdf.set_metadata({"title": "Readback V1 Manual"})
        pdf.save(target)
    return target


@pytest.fixture
def sample_tree():
    """Return a sample PageIndex tree structure dict for testing."""
    return {
        "doc_name": "Sample Document",
        "doc_description": "A sample document used for unit testing.",
        "structure": [
            {
                "title": "Introduction",
                "node_id": "node-1",
                "start_index": 0,
                "end_index": 120,
                "summary": "Overview of the document topic.",
                "text": "This document introduces the core concepts of the system.",
                "nodes": [
                    {
                        "title": "Background",
                        "node_id": "node-1-1",
                        "start_index": 0,
                        "end_index": 60,
                        "summary": "Historical context.",
                        "text": "Background information on the subject.",
                        "nodes": [],
                    },
                    {
                        "title": "Motivation",
                        "node_id": "node-1-2",
                        "start_index": 61,
                        "end_index": 120,
                        "summary": "Why this work matters.",
                        "text": "Explanation of the motivation behind this work.",
                        "nodes": [],
                    },
                ],
            },
            {
                "title": "Conclusion",
                "node_id": "node-2",
                "start_index": 121,
                "end_index": 200,
                "summary": "Summary of findings.",
                "text": "The system performs well under the described conditions.",
                "nodes": [],
            },
        ],
    }
