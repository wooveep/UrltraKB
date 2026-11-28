"""Deck target — HTML slide-deck generator. Second Generator target after skill.

This package mirrors ultrakb/skill/ structurally. Today it owns:
* path construction — ``deck_dir`` / ``decks_root`` / ``deck_workspace_dir``

A deck is a single self-contained ``index.html`` file at
``<kb>/output/decks/<name>/index.html``. Workspace iteration history lives
at ``<kb>/output/decks/<name>-workspace/iteration-N/``.
"""

from __future__ import annotations

import unicodedata
from pathlib import Path

__all__ = [
    "decks_root",
    "deck_dir",
    "deck_workspace_dir",
    "validate_deck_name",
]


def validate_deck_name(name: str) -> str | None:
    """Validate a Deck name used as one portable output directory component."""
    if not name:
        return "Deck name must not be empty."
    if len(name) > 64:
        return "Deck name must be at most 64 characters."
    if (
        name != name.strip()
        or name.startswith("-")
        or name.endswith("-")
        or "--" in name
        or name != name.casefold()
        or not unicodedata.is_normalized("NFC", name)
        or any(not (char.isalpha() or char.isdecimal() or char in " -") for char in name)
    ):
        return (
            "Invalid deck name. Use Chinese or lowercase letters, digits, spaces, "
            "and single dashes between words."
        )
    if len(name.encode("utf-8")) + len("-workspace") > 255:
        return "Deck name is too long for an output directory."
    return None


def decks_root(kb_dir: Path) -> Path:
    """``<kb>/output/decks`` — the directory holding every compiled deck."""
    return kb_dir / "output" / "decks"


def deck_dir(kb_dir: Path, deck_name: str) -> Path:
    """``<kb>/output/decks/<name>`` — one compiled deck's home."""
    return decks_root(kb_dir) / deck_name


def deck_workspace_dir(kb_dir: Path, deck_name: str) -> Path:
    """``<kb>/output/decks/<name>-workspace`` — iteration history for a deck."""
    return decks_root(kb_dir) / f"{deck_name}-workspace"


DEFAULT_DECK_SKILL = "ultrakb-deck-neon"
