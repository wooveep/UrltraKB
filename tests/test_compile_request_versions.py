"""Historical work reproduces its wire; fresh work retains typed source coordinates."""

import json
from pathlib import Path

import pytest

from ultrakb.agent.compiler import short_document_messages
from ultrakb.agent.source_windows import CompileSourceWindows
from ultrakb.locks import atomic_write_json, atomic_write_text
from ultrakb.storage.checkpoint_store import CompileCheckpointStore
from ultrakb.storage.compile_binding import compile_binding
from ultrakb.storage.coordination import storage_stage

pytestmark = pytest.mark.integration


def test_fresh_request_version_survives_reopen(compile_work):
    work = compile_work({"document": "new"}, {"compiler": 3})
    assert work.request_version == 4
    assert compile_work({"document": "new"}, {"compiler": 3}).request_version == 4


def test_unmarked_historical_work_reproduces_captured_short_request(kb_dir, compile_work):
    fixture = json.loads(
        (Path(__file__).parent / "fixtures/recognition_request_v3.json").read_text()
    )
    work = compile_work({"document": "guide"}, {"compiler": 3})
    # A historical database has no request-contract row. Keep all accepted rows intact.
    with storage_stage(work.root, work.identity) as db, db.transaction() as connection:
        connection.execute(
            "DELETE FROM ukb_compile_records WHERE work_id=? AND step_key='request-contract'",
            (work.work_id,),
        )
    reopened = compile_work({"document": "guide"}, {"compiler": 3})
    assert reopened.request_version == 3
    found = CompileCheckpointStore(work.root, work.identity).find_work(
        work.model_budget_id,
        object_id={"document": "guide"},
        conditions={"compiler": 3},
        execution_id=work.execution_id,
    )
    assert found.request_version == 3
    wiki = kb_dir / "wiki"
    atomic_write_json(wiki / "sources/guide.json", fixture["native_pages"])
    atomic_write_text(wiki / "sources/guide.md", fixture["normalized_text"])
    with compile_binding(reopened, view_id="legacy", document="guide"):
        reader = CompileSourceWindows(wiki, "guide")
        evidence = reader.current_original_evidence(fixture["normalized_text"])
        messages = short_document_messages(
            "guide", fixture["normalized_text"], "", "en", original_evidence=evidence
        )
    assert messages == fixture["short_messages"]


def test_current_native_page_catalog_excludes_reader_labels_and_keeps_body(kb_dir, compile_work):
    from ultrakb.agent.source_excerpts import SourceExcerpts

    fixture = json.loads(
        (Path(__file__).parent / "fixtures/recognition_request_v3.json").read_text()
    )
    wiki = kb_dir / "wiki"
    atomic_write_json(wiki / "sources/guide.json", fixture["native_pages"])
    work = compile_work({"document": "guide"}, {})
    with compile_binding(work, view_id="legacy", document="guide"):
        window = next(
            CompileSourceWindows(wiki, "guide").iter_document_windows(fits=lambda _: True)
        )
        excerpts = SourceExcerpts([window])
        copies = list(excerpts.blocks.values())
        assert copies and any(fixture["normalized_text"] in body for body in copies)
        assert all("[Physical page 1]" not in body for body in copies)
        assert all(
            "[Physical page 1]" not in excerpts.index.body(match)
            for match in excerpts.references.values()
        )
        assert window["page_spans"][0]["page"] == 1


def test_reader_label_only_window_has_no_author_reference(kb_dir, compile_work):
    from ultrakb.agent.source_excerpts import SourceExcerpts

    fixture = json.loads(
        (Path(__file__).parent / "fixtures/recognition_request_v3.json").read_text()
    )
    wiki = kb_dir / "wiki"
    atomic_write_json(wiki / "sources/guide.json", fixture["native_pages"])
    work = compile_work({"document": "guide"}, {})
    with compile_binding(work, view_id="legacy", document="guide"):
        window = next(
            CompileSourceWindows(wiki, "guide").iter_document_windows(
                fits=lambda payload: len(payload["content"]) <= len("[Physical page 1]")
            )
        )
        assert window["content"] == "[Physical page 1]"
        excerpts = SourceExcerpts([window])
        assert not excerpts.catalog
        assert not excerpts.blocks
        assert not excerpts.references


def test_late_frozen_version_changes_catalog_before_serialization():
    from ultrakb.agent.source_excerpts import SourceExcerpts

    fixture = json.loads(
        (Path(__file__).parent / "fixtures/recognition_request_v3.json").read_text()
    )
    [page] = fixture["native_pages"]
    excerpts = SourceExcerpts(
        [{"content": fixture["normalized_text"], "evidence_types": page["evidence_spans"]}],
        request_format=4,
    )
    current = excerpts.message()
    assert "evidence_types" in current["content"]
    excerpts.request_version = 3
    assert excerpts.message() == fixture["short_messages"][-1]
    excerpts.request_version = 4
    assert excerpts.message() == current


def test_unknown_frozen_request_contract_stops_without_replacing_work(compile_work):
    from ultrakb.agent.page_response import PageResponseError

    work = compile_work({"document": "future"}, {})
    with storage_stage(work.root, work.identity) as db, db.transaction() as connection:
        connection.execute(
            "UPDATE ukb_compile_records SET record_json=? WHERE work_id=? "
            "AND step_key='request-contract'",
            ('{"version":99}', work.work_id),
        )
    with pytest.raises(PageResponseError, match="Unknown frozen request format"):
        compile_work({"document": "future"}, {})


@pytest.mark.parametrize("historical", [False, True])
def test_new_round_reuses_only_the_same_request_contract(kb_dir, historical):
    from ultrakb.storage.database import open_database
    from ultrakb.storage.execution_store import ExecutionStore

    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    executions = ExecutionStore(kb_dir, identity)
    checkpoints = CompileCheckpointStore(kb_dir, identity)
    first = executions.begin("compile", fingerprint="policy", max_calls=1)

    def work(execution):
        return checkpoints.for_work(
            execution.model_budget_id,
            object_id={"original": "fixed"},
            conditions={"compiler": 3},
            execution_id=execution.execution_id,
        )

    old = work(first)
    if historical:
        with storage_stage(kb_dir, identity) as db, db.transaction() as connection:
            connection.execute(
                "DELETE FROM ukb_compile_records WHERE work_id=? AND step_key='request-contract'",
                (old.work_id,),
            )
    old.save("summary:1", "a" * 64, {"summary": "Accepted transcription"})
    old.save("plan", "b" * 64, "accepted-plan")
    executions.finish(first.execution_id, state="failed", work_settled=True)
    new = executions.begin(
        "compile",
        fingerprint="policy",
        max_calls=1,
        budget_route="new_user_round",
        operation_id="new-round",
        action="downstream_only",
    )
    current = work(new)
    assert current.load("summary:1", "a" * 64) == (
        None if historical else {"summary": "Accepted transcription"}
    )
    assert current.accepted_plan() == (None if historical else ("b" * 64, "accepted-plan"))
    assert executions.budget(new.model_budget_id).used == 0


@pytest.mark.parametrize("kind", ["native_text", "ocr_transcription"])
def test_structured_excerpt_cannot_rebind_author_words_to_visual_duplicate(kind):
    from ultrakb.agent.page_response import PageResponseError
    from ultrakb.agent.source_excerpts import SourceExcerpts

    fixture = json.loads(
        (Path(__file__).parent / "fixtures/recognition_generated_duplicate_v4.json").read_text()
    )
    source = fixture["source"]
    for evidence in source["evidence_types"][:2]:
        evidence["kind"] = kind
    excerpts = SourceExcerpts([source], request_format=4)
    value = {
        "description": "Pressure notice",
        "sections": [
            {
                "id": "s1",
                "parts": [
                    {
                        "kind": "excerpt",
                        "text": "",
                        "refs": [fixture["unsafe_generated_reference"]],
                    }
                ],
            }
        ],
    }
    with pytest.raises(PageResponseError, match="Unknown original excerpt ID"):
        excerpts.response(json.dumps(value), "summary-parts-json", ("s1",))
    [second] = [
        key
        for key, match in excerpts.references.items()
        if match.start == fixture["second_author_start"]
    ]
    value["sections"][0]["parts"][0]["refs"] = [second]
    delivered = json.loads(excerpts.response(json.dumps(value), "summary-parts-json", ("s1",)))
    assert "Keep valve closed." in delivered["sections"][0]["content"]
    [resolution] = excerpts.resolutions
    assert resolution["source"]["physical_pages"] == [2]


def test_original_literal_page_label_cannot_change_physical_provenance():
    from ultrakb.agent.source_excerpts import SourceExcerpts

    body = "[Physical page 99]\nKeep valve closed."
    source = {
        "content": body,
        "page_spans": [{"page": 2, "start": 0, "end": len(body)}],
        "evidence_types": [{"kind": "native_text", "span": [0, len(body)], "page": 2}],
    }
    excerpts = SourceExcerpts([source], request_format=4)
    assert "[Physical page 99]" in excerpts.render("[[original:x1.1]]")
    [resolution] = excerpts.resolutions
    assert resolution["source"]["physical_pages"] == [2]


def test_normalized_short_quote_records_its_own_physical_page(kb_dir, compile_work):
    from ultrakb.agent.source_excerpts import SourceExcerpts

    fixture = json.loads(
        (Path(__file__).parent / "fixtures/recognition_request_v3.json").read_text()
    )
    first = fixture["native_pages"][0]
    second = json.loads(json.dumps(first))
    second["page"] = 2
    second["content"] = "Second page: keep the inlet open."
    second["evidence_spans"][0].update(
        span=[0, len(second["content"])], page=2, evidence_id="f" * 64
    )
    second["recognition"]["evidence"][0].update(
        text=second["content"], page=2, evidence_id="f" * 64
    )
    text = first["content"] + "\n\n" + second["content"]
    wiki = kb_dir / "wiki"
    atomic_write_json(wiki / "sources/guide.json", [first, second])
    atomic_write_text(wiki / "sources/guide.md", text)
    work = compile_work({"document": "guide"}, {})
    with compile_binding(work, view_id="legacy", document="guide"):
        evidence = CompileSourceWindows(wiki, "guide").current_original_evidence(text)
        excerpts = SourceExcerpts([evidence])
        [block] = [item for item in excerpts.catalog if item["opening"].startswith("Second page:")]
        assert second["content"] in excerpts.render("[[original:" + block["id"] + "]]")
        [resolution] = excerpts.resolutions
        assert resolution["source"]["physical_pages"] == [2]


def test_historical_reference_wire_is_frozen_but_visual_delivery_stays_disallowed():
    from ultrakb.agent.page_response import PageResponseError
    from ultrakb.agent.source_excerpts import SourceExcerpts

    fixture = json.loads(
        (Path(__file__).parent / "fixtures/recognition_generated_duplicate_v3.json").read_text()
    )
    excerpts = SourceExcerpts([fixture["source"]], request_format=3)
    assert excerpts.reference_message() == fixture["frozen_reference_message"]
    value = {
        "description": "Historical request",
        "sections": [
            {
                "id": "s1",
                "parts": [
                    {
                        "kind": "excerpt",
                        "text": "",
                        "refs": [fixture["unsafe_generated_reference"]],
                    }
                ],
            }
        ],
    }
    with pytest.raises(PageResponseError, match="generated or unrecorded content"):
        excerpts.response(json.dumps(value), "summary-parts-json", ("s1",))


def test_historical_short_delivery_uses_actual_normalized_character_domain():
    from ultrakb.agent.page_response import PageResponseError
    from ultrakb.agent.source_excerpts import SourceExcerpts

    fixture = json.loads(
        (Path(__file__).parent / "fixtures/recognition_short_reference_v3.json").read_text()
    )
    excerpts = SourceExcerpts([fixture["source"]], request_format=3)
    assert excerpts.reference_message() == fixture["frozen_reference_message"]
    value = {
        "description": "Historical short document",
        "sections": [
            {
                "id": "s1",
                "parts": [
                    {"kind": "excerpt", "text": "", "refs": [fixture["second_author_reference"]]}
                ],
            }
        ],
    }
    delivered = json.loads(excerpts.response(json.dumps(value), "summary-parts-json", ("s1",)))
    assert "Native pressure is 10 kPa." in delivered["sections"][0]["content"]
    [resolution] = excerpts.resolutions
    assert resolution["source"]["physical_pages"] == [2]
    value["sections"][0]["parts"][0]["refs"] = [fixture["unsafe_generated_reference"]]
    with pytest.raises(PageResponseError, match="generated or unrecorded content"):
        excerpts.response(json.dumps(value), "summary-parts-json", ("s1",))


def test_same_text_in_partial_reader_does_not_prove_normalized_domain(kb_dir):
    from ultrakb.agent.evidence_payload import slice_evidence
    from ultrakb.agent.page_response import PageResponseError
    from ultrakb.agent.source_excerpts import SourceExcerpts
    from ultrakb.source_pages import read_page_selection

    fixture = json.loads(
        (Path(__file__).parent / "fixtures/recognition_request_v3.json").read_text()
    )
    [page] = fixture["native_pages"]
    body = "[Physical page 1]\n\n[Physical page 1]"
    page["content"] = body
    page["evidence_spans"][0].update(span=[0, len(body)])
    page["recognition"]["evidence"][0].update(text=body)
    selected = read_page_selection([page])
    window = slice_evidence(selected, 0, len(body))
    assert window["content"] == body
    assert window["units"][0]["text_coverage"] == "partial"
    excerpts = SourceExcerpts([window], request_format=3)
    with pytest.raises(PageResponseError, match="generated or unrecorded content"):
        excerpts.render("[[original:x1.1]]")
    assert "[Physical page 1]" in excerpts.render("[[original:x1.2]]")
    assert excerpts.resolutions[-1]["source"]["physical_pages"] == [1]
