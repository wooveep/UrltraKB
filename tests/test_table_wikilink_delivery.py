"""Table aliases survive page validation, publication cleaning, and paid-response replay."""

import json

import pytest
from test_create_capacity import creation_inputs
from test_page_link_capacity import model_send as _model_send

from ultrakb.agent.create_generation import prepare_page_creation
from ultrakb.agent.link_registry import FrozenLinkRegistry, LinkTarget
from ultrakb.content_blocks import markdown_layout
from ultrakb.lint import _extract_wikilinks, strip_ghost_wikilinks

pytestmark = pytest.mark.integration
model_send = _model_send


@pytest.mark.asyncio
@pytest.mark.parametrize("escapes", [1, 2])
@pytest.mark.parametrize("suffix", ["", "</tool-parameter>\n</tool-invoke>\n"])
async def test_table_links_complete_creation_and_resume_without_another_send(
    kb_dir, model_send, escapes, suffix
):
    options, _, _ = creation_inputs(kb_dir, limit=1000000)
    options["page"] = "entities/platform.md"
    options["link_registry"] = FrozenLinkRegistry([LinkTarget("entities/controller")])
    table = (
        "| Component | Role |\n| --- | --- |\n| [[entities/controller"
        + "\\" * escapes
        + "|Controller]] | Management |"
    )
    sends = []

    def deliver(messages):
        sends.append(messages)
        return (
            json.dumps({"description": "Platform.", "type": "product", "content": table}) + suffix
        )

    model_send.respond = deliver
    first = await prepare_page_creation(**options).generate()
    expected = (
        "| Component | Role |\n| --- | --- |\n| [[entities/controller\\|Controller]] | Management |"
    )
    assert first["content"] == expected
    assert _extract_wikilinks(first["content"]) == ["entities/controller"]
    assert strip_ghost_wikilinks(first["content"], {"entities/controller"}) == (expected, [])
    tokens, _ = markdown_layout(first["content"])
    assert sum(t.type == "td_open" for t in tokens) == 2
    resumed = prepare_page_creation(**options)
    assert resumed.missing == 0
    assert await resumed.generate() == first
    assert len(sends) == 1


@pytest.mark.asyncio
async def test_repaired_json_still_resolves_unknown_links_before_accepting_the_page(
    kb_dir, model_send
):
    options, _, checkpoints = creation_inputs(kb_dir, limit=1000000)
    options["link_registry"] = FrozenLinkRegistry([LinkTarget("entities/controller")])
    sends = []

    def deliver(messages):
        sends.append(messages)
        if len(sends) == 1:
            return (
                json.dumps({"description": "Platform.", "content": "See [[Control plane]]."})
                + "</tool-parameter>\n"
            )
        assert "Resolve one wiki link identity" in messages[0]["content"]
        data = json.loads(messages[-1]["content"].partition("\n")[2])
        assert data["name"] == "Control plane"
        return json.dumps(
            {
                "resolutions": [
                    {"id": data["id"], "status": "matched", "paths": ["entities/controller"]}
                ]
            }
        )

    model_send.respond = deliver
    result = await prepare_page_creation(**options).generate()
    assert result["content"] == "See [[entities/controller]]."
    from compile_work_fixtures import invalid_responses

    assert any(r["code"] == "page_link_unresolved" for r in invalid_responses(checkpoints))
    assert await prepare_page_creation(**options).generate() == result
    assert len(sends) == 2
