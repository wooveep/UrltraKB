"""Compatibility re-export; implementation now lives in :mod:`ultrakb.runtime.chat_outbox`."""

from ultrakb.runtime.chat_outbox import ChatOutbox as ChatOutbox
from ultrakb.runtime.chat_outbox import Submission as Submission

__all__ = ["ChatOutbox", "Submission"]
