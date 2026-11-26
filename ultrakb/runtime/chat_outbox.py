"""Durable accepted questions while the knowledge base is busy.

Owned by ``ultrakb.runtime`` so the Sidecar daemon and runtime workers share one
GUI-free implementation. Stable attempt IDs make recovery idempotent across the
two atomic file writes.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from time import time_ns
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from ultrakb.lifecycle import KnowledgeBaseRemoved, current_generation, expected_generation
from ultrakb.locks import atomic_write_json, file_write_lock

if TYPE_CHECKING:
    from ultrakb.agent.answer_style import AnswerStyle
    from ultrakb.application.document_actions import DocumentIdentity
    from ultrakb.runtime.requests import ContinueConversation


@dataclass(frozen=True)
class Submission:
    id: str
    order: int


class ChatOutbox:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def _directory(self, root: Path) -> Path:
        return self.directory / sha256(str(root).encode()).hexdigest()

    def accept(
        self,
        root: Path,
        identity: str,
        message: str,
        *,
        new: bool,
        after_turn: int = 0,
        view_id: str = "legacy",
        database_identity: Any = None,
        auto_answer: bool = False,
        focus: tuple[DocumentIdentity, ...] = (),
        answer_style: AnswerStyle | None = None,
    ) -> Submission:
        from ultrakb.storage.database import open_database

        with open_database(root, expected=database_identity, read_only=True) as db:
            database_identity = db.identity
        record: dict[str, Any] = {
            "id": uuid4().hex,
            "database_identity": asdict(database_identity),
            "session_id": identity,
            "message": message,
            "new": new,
            "generation": current_generation(root),
            "after_turn": after_turn,
            "view_id": view_id,
        }
        if auto_answer:
            record.update(auto_answer=True, focus=[asdict(item) for item in focus], root=str(root))
            if answer_style is not None:
                record["answer_style"] = answer_style
        directory = self._directory(root)
        with file_write_lock(directory / ".lock"):
            counter = directory / "sequence"
            sequence = json.loads(counter.read_text()) if counter.exists() else 0
            if type(sequence) is not int or sequence < 0:
                raise ValueError("Invalid saved submission sequence")
            record["sequence"] = max(sequence + 1, time_ns())
            atomic_write_json(counter, record["sequence"])
            atomic_write_json(directory / (record["id"] + ".json"), record)
        return Submission(record["id"], record["sequence"])

    def discard(self, root: Path, identity: str) -> None:
        directory = self._directory(root)
        if not directory.is_dir():
            return
        with file_write_lock(directory / ".lock"):
            (directory / (identity + ".json")).unlink(missing_ok=True)

    def has_pending(self, root: Path) -> bool:
        """Return True if at least one queued chat submission exists for ``root``."""
        directory = self._directory(root)
        if not directory.is_dir():
            return False
        return any(directory.glob("*.json"))

    def pending_roots(self) -> tuple[Path, ...]:
        """Restore watches for accepted questions after the Sidecar restarts."""
        roots = set()
        for path in self.directory.glob("*/*.json"):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
                if record.get("auto_answer") is not True:
                    continue
                root = Path(record["root"])
                if root.is_absolute() and self._directory(root) == path.parent:
                    roots.add(root)
            except (OSError, AttributeError, KeyError, TypeError, ValueError):
                continue
        return tuple(sorted(roots))

    def list_pending(self, root: Path) -> list[dict[str, Any]]:
        """Return queued chat submission records for ``root`` ordered by sequence."""
        directory = self._directory(root)
        if not directory.is_dir() or not any(directory.glob("*.json")):
            return []
        with file_write_lock(directory / ".lock"):
            records: list[dict[str, Any]] = []
            for path in sorted(directory.glob("*.json")):
                try:
                    record = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(record, dict) and record.get("id") == path.stem:
                    records.append(record)
        return sorted(records, key=lambda entry: int(entry.get("sequence", 0)))

    def recover(
        self,
        root: Path,
        *,
        exclude: Collection[str] = (),
        on_wait: Callable[[], None] | None = None,
        submit: Callable[[ContinueConversation, str], str] | None = None,
    ) -> str | None:
        from ultrakb.application.document_actions import DocumentIdentity
        from ultrakb.application.sessions import retain_pending_conversation
        from ultrakb.runtime.requests import ContinueConversation
        from ultrakb.storage.database import DatabaseIdentity, open_database

        directory = self._directory(root)
        if not directory.exists():
            return None
        with file_write_lock(directory / ".lock", on_wait=on_wait):
            records: list[dict[str, Any]] = []
            for path in sorted(directory.glob("*.json")):
                if path.stem in exclude:
                    continue
                record = json.loads(path.read_text(encoding="utf-8"))
                if (
                    not isinstance(record, dict)
                    or record.get("id") != path.stem
                    or any(
                        not isinstance(record.get(k), str)
                        for k in ("session_id", "message", "generation")
                    )
                    or type(record.get("new")) is not bool
                    or type(record.get("sequence")) is not int
                    or type(record.get("after_turn")) is not int
                    or record["after_turn"] < 0
                    or not isinstance(record.get("database_identity"), dict)
                ):
                    raise ValueError("Invalid saved chat submission")
                records.append(record)
        for record in sorted(records, key=lambda entry: entry["sequence"]):
            try:
                with expected_generation(root, record["generation"]):
                    expected = DatabaseIdentity(**record["database_identity"])
                    with open_database(root, read_only=True) as db:
                        current = db.identity
                    if current != expected:
                        self.discard(root, record["id"])
                        continue
                    retained = retain_pending_conversation(
                        root,
                        record["session_id"],
                        record["id"],
                        record["message"],
                        identity=expected,
                        new=record["new"],
                        after_turn=record["after_turn"],
                        order=record["sequence"],
                        view_id=record.get("view_id", "legacy"),
                        on_wait=on_wait,
                    )
                    if record.get("auto_answer") is True and retained == "retained":
                        if submit is None:
                            continue
                        request = ContinueConversation(
                            record["message"],
                            session_id=record["session_id"],
                            attempt_id=record["id"],
                            submission_order=record["sequence"],
                            view_id=record.get("view_id", "legacy"),
                            focus=tuple(DocumentIdentity(**item) for item in record["focus"]),
                            answer_style=record.get("answer_style"),
                            queued_database_identity=expected,
                        )
                        return submit(request, record["generation"])
            except KnowledgeBaseRemoved:
                pass  # The directory was replaced after admission.
            self.discard(root, record["id"])
        return None


__all__ = ["ChatOutbox", "Submission"]
