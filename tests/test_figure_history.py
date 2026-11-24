"""Image provenance survives page edits, portable copies and actual Qt rendering."""

import json

from figure_fixtures import record_markdown
from PIL import Image

from ultrakb.agent.page_figures import PageFigures, split_gallery
from ultrakb.agent.page_updates import PageUpdate
from ultrakb.figure_assets import freeze_figures, relative_figure


def original_figures(wiki):
    (wiki / "sources/images").mkdir(parents=True)
    # Identical bytes at separate positions are distinct occurrences.
    Image.new("RGB", (80, 40), "red").save(wiki / "sources/images/图 片.png")
    raw = record_markdown(
        wiki,
        "sources/manual.md",
        "# Install\n![安装](<images/图 片.png>)\n\n# Maintain\n![维护](<images/图 片.png>)\n",
    )
    return freeze_figures(wiki, "sources/manual.content.json", raw, {})


def test_body_updates_keep_unedited_bindings_and_demote_ambiguous_old_figures(tmp_path):
    wiki = tmp_path / "wiki"
    first, second = original_figures(wiki)
    context = PageFigures(wiki, ({"id": "install", "figures": [first.occurrence_id]},), (first,))
    old = context.decorate(
        "concepts/operations.md",
        {"content": "# Install\nDisconnect.\n\n# Maintain\nInspect.", "source_ranges": ["install"]},
    )["content"]
    # A known inline binding in an unedited section remains current.
    second_context = PageFigures(
        wiki, ({"id": "maintain", "figures": [second.occurrence_id]},), (second,)
    )
    old = second_context.decorate(
        "concepts/operations.md",
        {"content": split_gallery(old)[0], "source_ranges": ["maintain"]},
        previous=old,
    )["content"]
    inline = f"![Maintenance]({relative_figure(wiki, 'concepts/operations.md', second.asset_path)})"
    # Same bytes cannot prove which occurrence supports this body: retain both as
    # history when there is no occurrence-specific inline binding.
    patch = PageUpdate(old, source_ranges=("empty-section",))
    assert "records:" not in str(patch.request())
    target = next(b["id"] for b in patch.request()["blocks"] if "Disconnect." in b["text"])
    applied = patch.apply(
        json.dumps(
            {
                "status": "updated",
                "base_sha256": patch.digest,
                "edits": [
                    {
                        "operation": "replace",
                        "block_id": target,
                        "content": "New installation rule.",
                    }
                ],
                "source_ranges": ["empty-section"],
            }
        ),
        current=old,
    )
    empty = PageFigures(wiki, ({"id": "empty-section", "figures": []},), ())
    updated = empty.decorate("concepts/operations.md", applied, previous=old, replaced=True)[
        "content"
    ]
    body, entries = split_gallery(updated)
    assert "Inspect." in body and inline not in body
    assert len(entries) == 2 and all(e["historical"] for e in entries)
    repeated = empty.decorate(
        "concepts/operations.md", {**applied, "content": body}, previous=updated
    )["content"]
    assert split_gallery(repeated)[1] == entries
    assert len({e["figure"]["asset_path"] for e in entries}) == 1
