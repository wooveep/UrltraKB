"""Tests for source verification fixes and Studio Deck/Skill upgrades."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from processing_fixtures import publish_processed_source

from ultrakb.agent.skills import scan_local_skills
from ultrakb.api import create_app
from ultrakb.api_models import DeckRequest
from ultrakb.application.answer_citations import (
    _pages_spec_from_locations,
    _reference_content,
    capture_answer_citations,
)
from ultrakb.application.query_views import resolve_query_views
from ultrakb.application.storage_sources import _payload
from ultrakb.locks import atomic_write_text, kb_ingest_lock

pytest_plugins = ("processing_fixtures",)


def test_storage_sources_payload_scopes_images_to_selected_pages(monkeypatch) -> None:
    """Requesting page 1-1 must return only page 1's images, deduped by digest."""
    raw_pages = [
        {
            "page": 1,
            "content": "Cover page text",
            "images": [{"path": "images/doc/p1.png", "digest": "dig-p1"}],
        },
        {
            "page": 2,
            "content": "Second page text",
            "images": [{"path": "images/doc/p2.png", "digest": "dig-p2"}],
        },
    ]
    raw_bytes = json.dumps(raw_pages).encode("utf-8")

    files = [
        SimpleNamespace(path="pages.json", digest="dig-pages"),
        SimpleNamespace(path="images/doc/p1.png", digest="dig-p1"),
        SimpleNamespace(path="images/doc/p2.png", digest="dig-p2"),
    ]
    decision = SimpleNamespace(
        length_class="long",
        execution_mode="indexed",
        model_dump=lambda mode="json": {"length_class": "long", "execution_mode": "indexed"},
    )
    processing = SimpleNamespace(
        source_kind="pages",
        source_path="pages.json",
        content_state="content",
        fingerprint="fp-1",
        decision=decision,
        files=files,
    )
    target = SimpleNamespace(
        unit_id="unit-1",
        doc_name="doc",
        source_revision_id="srev-1",
        unit_revision_id="urev-1",
        processing_id="proc-1",
        source_id="src-1",
    )
    source = SimpleNamespace(
        source_id="src-1",
        label="doc.pdf",
        revision_id="srev-1",
        removed=False,
        contribution_empty=False,
    )

    class _FakeCatalog:
        def processing(self, _pid: str):
            return processing

        def unit(self, _uid: str):
            return target

        def read_processed(self, _pid: str, name: str) -> bytes:
            assert name == "pages.json"
            return raw_bytes

    monkeypatch.setattr(
        "ultrakb.application.storage_conversion_metadata.conversion_metadata",
        lambda *_a, **_kw: {},
    )
    monkeypatch.setattr(
        "ultrakb.application.recognition_reading.processing_summary",
        lambda *_a, **_kw: None,
    )

    payload = _payload(
        _FakeCatalog(),
        source,
        target,
        publication=None,
        retained=False,
        view_id="default",
        pages="1-1",
        chars=None,
        blocks=None,
    )
    assert payload["page_range"] == [1]
    assert payload["images"] == [{"path": "images/doc/p1.png", "digest": "dig-p1"}]


def test_storage_sources_keeps_repeated_figures_in_retained_page_snapshots(monkeypatch) -> None:
    """Stored placements lack margin proof and must remain readable across pages."""
    raw_pages = [
        {
            "page": p,
            "content": f"Page {p} body",
            "images": [
                {"path": "images/doc/logo.png", "digest": "dig-logo"},
                *([{"path": "images/doc/arch.png", "digest": "dig-arch"}] if p == 3 else []),
            ],
        }
        for p in range(1, 7)
    ]
    raw_bytes = json.dumps(raw_pages).encode("utf-8")

    files = [
        SimpleNamespace(path="pages.json", digest="dig-pages"),
        SimpleNamespace(path="images/doc/logo.png", digest="dig-logo"),
        SimpleNamespace(path="images/doc/arch.png", digest="dig-arch"),
    ]
    decision = SimpleNamespace(
        length_class="long",
        execution_mode="indexed",
        model_dump=lambda mode="json": {"length_class": "long", "execution_mode": "indexed"},
    )
    processing = SimpleNamespace(
        source_kind="pages",
        source_path="pages.json",
        content_state="content",
        fingerprint="fp-2",
        decision=decision,
        files=files,
    )
    target = SimpleNamespace(
        unit_id="unit-1",
        doc_name="doc",
        source_revision_id="srev-1",
        unit_revision_id="urev-1",
        processing_id="proc-1",
        source_id="src-1",
    )
    source = SimpleNamespace(
        source_id="src-1",
        label="doc.pdf",
        revision_id="srev-1",
        removed=False,
        contribution_empty=False,
    )

    class _FakeCatalog:
        def processing(self, _pid: str):
            return processing

        def unit(self, _uid: str):
            return target

        def read_processed(self, _pid: str, name: str) -> bytes:
            assert name == "pages.json"
            return raw_bytes

    monkeypatch.setattr(
        "ultrakb.application.storage_conversion_metadata.conversion_metadata",
        lambda *_a, **_kw: {},
    )
    monkeypatch.setattr(
        "ultrakb.application.recognition_reading.processing_summary",
        lambda *_a, **_kw: None,
    )

    p1 = _payload(
        _FakeCatalog(),
        source,
        target,
        publication=None,
        retained=False,
        view_id="default",
        pages="1-1",
        chars=None,
        blocks=None,
    )
    assert p1["images"] == [{"path": "images/doc/logo.png", "digest": "dig-logo"}]

    p3 = _payload(
        _FakeCatalog(),
        source,
        target,
        publication=None,
        retained=False,
        view_id="default",
        pages="3-3",
        chars=None,
        blocks=None,
    )
    assert {image["path"] for image in p3["images"]} == {
        "images/doc/logo.png",
        "images/doc/arch.png",
    }


def test_capture_citations_captures_returned_reads_without_wikilinks(
    kb_dir: Path, processing_only
) -> None:
    """Only explicitly mentioned pages with matching original receipts become citations."""
    path = kb_dir / "raw" / "winsphere.md"
    with kb_ingest_lock(kb_dir / ".ultrakb"):
        atomic_write_text(path, "# WinSphere\n\nWinSphere runs on KVM.")
    retained = processing_only(path)
    publish_processed_source(kb_dir, retained.source_id)

    selection = resolve_query_views(kb_dir)
    view = selection.views[0]
    stored_path = next(p for p in view.files if p.startswith("sources/"))
    digest = view.files[stored_path]

    natural_answer = "WinSphere 采用 KVM 底层架构（P13），支持平滑迁移（第 20 页）。"
    returned_reads = [
        {"path": stored_path, "digest": digest, "location": {"pages": "13"}},
        {"path": stored_path, "digest": digest, "location": {"pages": "20"}},
        {"path": stored_path, "digest": digest, "location": {"pages": "99"}},
    ]

    snapshot = capture_answer_citations(natural_answer, selection, returned_reads)
    refs = snapshot["references"]
    assert len(refs) == 1
    assert refs[0]["returned"] is True
    assert refs[0]["path"] == stored_path
    assert refs[0]["locations"] == [{"pages": [13, 20]}]
    assert (
        capture_answer_citations("你好，请问需要什么？", selection, returned_reads)["references"]
        == []
    )
    mixed = capture_answer_citations(
        "见 [[concepts/topic]]；原文（P20）给出迁移条件。", selection, returned_reads
    )["references"]
    assert [item["returned"] for item in mixed] == [False, True]
    assert mixed[1]["locations"] == [{"pages": [20]}]


def test_citation_page_reads_a_withdrawn_original_from_its_captured_publication(
    kb_dir: Path, monkeypatch, processing_only
) -> None:
    import io

    import pymupdf
    from PIL import Image

    from ultrakb.application.removal import remove_document

    path = kb_dir / "raw" / "historical.pdf"
    figure = io.BytesIO()
    Image.new("RGB", (80, 80), (28, 85, 146)).save(figure, format="PNG")
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((50, 60), "Captured evidence on page one.")
        page.insert_image(pymupdf.Rect(100, 120, 180, 200), stream=figure.getvalue())
        pdf.save(path)
    processed = processing_only(path)
    publish_processed_source(kb_dir, processed.source_id)
    selection = resolve_query_views(kb_dir)
    view = selection.views[0]
    source = next(item for item in view.native_inputs if item.endswith(".json"))
    [reference] = capture_answer_citations(
        f"[[{source}]]",
        selection,
        [{"path": source, "digest": view.files[source], "location": {"page": 1}}],
    )["references"]
    remove_document(kb_dir, processed.source_id)
    monkeypatch.setenv("ULTRAKB_KB_ROOT", str(kb_dir.parent))
    monkeypatch.delenv("ULTRAKB_API_TOKEN", raising=False)
    with TestClient(create_app()) as client:
        data = {"kb": kb_dir.name, "reference": reference, "page": 1}
        response = client.post("/api/v1/admin/citations/page", json=data)
        assert response.status_code == 200, response.text
        result = response.json()
        assert "Captured evidence" in result["content"]
        assert result["publication_id"] == reference["publication_id"]
        assert result["unit_revision_id"] == view.native_inputs[source][0]
        [image] = result["images"]
        asset = client.get(
            "/api/v1/document/source-image",
            params={
                "kb": kb_dir.name,
                "source_id": processed.source_id,
                "unit_revision_id": result["unit_revision_id"],
                "path": image["path"],
            },
        )
        assert asset.status_code == 200 and asset.content.startswith(b"\x89PNG")
        invalid = client.post(
            "/api/v1/admin/citations/page",
            json={**data, "reference": {**reference, "digest": "bad"}},
        )
        assert invalid.status_code == 400


def test_reference_content_slices_json_source_by_locations() -> None:
    """Verifying a multi-page PDF citation slices only the cited pages, not all pages."""
    raw_pages = [
        {"page": 1, "content": "Cover text only."},
        {"page": 13, "content": "WinSphere KVM architecture details on page 13."},
        {"page": 20, "content": "VMware vSphere migration steps on page 20."},
    ]
    data = json.dumps(raw_pages).encode("utf-8")
    reference = {
        "path": "sources/winsphere.json",
        "returned": True,
        "locations": [{"pages": "13"}, {"pages": "20"}],
    }

    assert _pages_spec_from_locations(reference["locations"]) == "13,20"
    content, note, _parent = _reference_content(data, Path("sources/winsphere.json"), reference)
    assert "page 13" in content
    assert "page 20" in content
    assert "Cover text only" not in content
    assert "本次返回的阅读位置" in note


def test_bundled_deck_business_skill_discovered_and_deck_request_accepts_skill_name(
    tmp_path: Path,
) -> None:
    """Built-in ultrakb-deck-business theme is auto-discovered and wired into DeckRequest."""
    skills = scan_local_skills(tmp_path)
    names = {item["name"] for item in skills}
    assert "ultrakb-deck-business" in names
    assert "ultrakb-deck-editorial" in names
    assert "ultrakb-deck-neon" in names

    req = DeckRequest(
        kb="demo",
        name="briefing",
        intent="10 页产品架构汇报",
        skill_name="ultrakb-deck-business",
    )
    assert req.skill_name == "ultrakb-deck-business"


def test_skill_read_endpoint_returns_skill_markdown(kb_dir: Path, monkeypatch) -> None:
    """GET /api/v1/skill/{name} returns SKILL.md markdown content for online Studio preview."""
    skill_md = "---\nname: arch-advisor\ndescription: Architecture advisor\n---\n\n# 架构选型顾问\n"

    from artifact_fixtures import publish_artifacts

    skill = kb_dir / "output/skills/arch-advisor"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(skill_md, encoding="utf-8")
    publish_artifacts(kb_dir, skill)

    monkeypatch.setenv("ULTRAKB_KB_ROOT", str(kb_dir.parent))
    app = create_app()
    client = TestClient(app)

    res = client.get("/api/v1/skill/arch-advisor", params={"kb": kb_dir.name})
    assert res.status_code == 200
    assert res.json() == {"name": "arch-advisor", "content": skill_md}

    missing = client.get("/api/v1/skill/nonexistent", params={"kb": kb_dir.name})
    assert missing.status_code == 404


def test_ingest_pdf_filters_margin_logos_but_preserves_repeated_body_images(tmp_path: Path) -> None:
    """Both PDF import paths keep repeated body images and filter positioned decoration."""
    import io

    import pymupdf
    from PIL import Image

    from ultrakb.images import convert_pdf_to_pages, extract_pdf_images

    def _png(w: int, h: int, color: tuple[int, int, int], pattern: bool = False) -> bytes:
        img = Image.new("RGB", (w, h), color)
        if pattern:
            for x in range(0, w, 4):
                for y in range(0, h, 4):
                    img.putpixel((x, y), (30, 90, 200))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    logo_bytes = _png(80, 40, (200, 40, 40), pattern=True)
    strip_bytes = _png(500, 32, (37, 99, 235))
    blank_bg_bytes = _png(240, 240, (255, 255, 255))
    diagram_bytes = _png(160, 120, (240, 248, 255), pattern=True)

    pdf_path = tmp_path / "whitepaper.pdf"
    with pymupdf.open() as doc:
        for p in range(1, 7):
            page = doc.new_page()
            page.insert_text((50, 50), f"Section {p} technical architecture body text.")
            # Header logo repeated on all 6 pages
            page.insert_image(pymupdf.Rect(50, 10, 130, 50), stream=logo_bytes)
            # Thin decorative divider bar on page 2
            if p == 2:
                page.insert_image(pymupdf.Rect(50, 80, 550, 112), stream=strip_bytes)
            # Large pure-white blank background rectangle on page 4
            if p == 4:
                page.insert_image(pymupdf.Rect(50, 120, 290, 360), stream=blank_bg_bytes)
            # This repeated bitmap carries the content of each page.
            page.insert_image(pymupdf.Rect(100, 420, 500, 720), stream=diagram_bytes)
        doc.save(pdf_path)

    pages = convert_pdf_to_pages(pdf_path, "whitepaper", tmp_path / "pages_imgs")
    assert len(pages) == 6
    for page in pages:
        assert len(page["images"]) == 1
        assert "![image](" in page["content"]

    extracted = extract_pdf_images(pdf_path, "whitepaper", tmp_path / "ext_imgs")
    assert list(extracted) == list(range(1, 7))
    assert all(len(images) == 1 for images in extracted.values())
