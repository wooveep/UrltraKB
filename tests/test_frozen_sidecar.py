"""Opt-in checks of the actual desktop distribution against its prepared input."""

import json
import os
from pathlib import Path

import pytest

from ultrakb.office.inventory import inventory, inventory_difference

pytestmark = [pytest.mark.integration, pytest.mark.native]


def test_frozen_desktop_preserves_the_complete_prepared_office_sidecar():
    program = os.environ.get("ULTRAKB_TEST_FROZEN_PROGRAM")
    source = os.environ.get("ULTRAKB_TEST_FROZEN_SOURCE")
    if not program or not source:
        pytest.skip("Explicit frozen desktop and prepared source required; no build or download")
    prepared = Path(source) / "ultrakb/office/assets/runtime"
    delivered = Path(program) / "_internal/ultrakb/office/assets/runtime"
    manifest = (prepared / "ultrakb-office.json").read_bytes()
    assert (delivered / "ultrakb-office.json").read_bytes() == manifest
    expected = json.loads(manifest)
    files, links = inventory(delivered)
    assert files == expected["files"], inventory_difference(expected["files"], files)
    assert links == expected["links"], inventory_difference(expected["links"], links)
