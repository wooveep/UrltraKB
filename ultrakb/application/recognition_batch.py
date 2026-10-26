"""A native visibility scope held until every explicitly submitted batch item ends."""

from contextlib import contextmanager
from contextvars import Context
from uuid import uuid4

from ultrakb.recognition.store import RecognitionStore, owner_context
from ultrakb.storage.database import open_database


class RecognitionBatch:
    def __init__(self, root, operation_id=None):
        with open_database(root, read_only=True) as db:
            self.identity = db.identity
        self.root = root
        self._context = Context()
        self._scope = RecognitionStore(root, self.identity).scope(
            "batch:" + (operation_id or uuid4().hex)
        )
        self.owner = self._context.run(self._scope.__enter__)
        self._closed = False

    def close(self):
        if not self._closed:
            self._closed = True
            self._context.run(self._scope.__exit__, None, None, None)


@contextmanager
def import_batch(root, context):
    """Adapters retain one context; only the private capability crosses workers."""
    if context.recognition_owner is not None:
        yield
        return
    batch = RecognitionBatch(root)
    context.recognition_owner = batch.owner
    try:
        yield
    finally:
        context.recognition_owner = None
        batch.close()


@contextmanager
def batch_member(root, context):
    with owner_context(root, context.recognition_owner):
        yield
