"""AIMD adaptive concurrency gate for bounded, rate-limit-aware LLM scheduling."""

from __future__ import annotations

import threading
import time
from typing import Any


def extract_retry_after(exc: BaseException) -> float | None:
    """Extract a positive numeric ``Retry-After`` header in seconds when present."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) if response is not None else None
    if headers is None:
        return None
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if raw is None:
        return None
    try:
        value = float(str(raw).strip())
    except ValueError:
        return None
    return value if value > 0 else None


def is_rate_limit_error(exc: BaseException) -> tuple[bool, float | None]:
    """Detect upstream rate limiting (429 / 503 / 529) and optional Retry-After."""
    status = getattr(exc, "status_code", None)
    if status in (429, 503, 529):
        return True, extract_retry_after(exc)
    name = type(exc).__name__
    if name == "RateLimitError":
        return True, extract_retry_after(exc)
    message = str(exc).lower()
    if "rate limit" in message or "too many requests" in message or "429" in message:
        return True, extract_retry_after(exc)
    return False, None


class AdaptiveConcurrencyGate:
    """Thread-safe AIMD concurrency gate compatible with ``BoundedSemaphore``.

    Starts at ``max_concurrency``. On an upstream rate-limit signal (429/529),
    multiplicatively halves the active slot limit (down to ``min_concurrency``)
    and optionally enforces a brief cooldown window. After
    ``recovery_threshold`` consecutive successful completions, additively
    recovers the limit by +1 up to ``max_concurrency``.
    """

    def __init__(
        self,
        max_concurrency: int,
        *,
        min_concurrency: int = 1,
        recovery_threshold: int = 8,
        max_cooldown_seconds: float = 30.0,
    ) -> None:
        if type(max_concurrency) is not int or max_concurrency < 1:
            raise ValueError("max_concurrency must be a positive integer")
        if type(min_concurrency) is not int or not 1 <= min_concurrency <= max_concurrency:
            raise ValueError("min_concurrency must be between 1 and max_concurrency")
        if type(recovery_threshold) is not int or recovery_threshold < 1:
            raise ValueError("recovery_threshold must be a positive integer")
        self._max_limit = max_concurrency
        self._min_limit = min_concurrency
        self._current_limit = max_concurrency
        self._recovery_threshold = recovery_threshold
        self._max_cooldown_seconds = float(max_cooldown_seconds)
        self._in_flight = 0
        self._consecutive_successes = 0
        self._cooldown_until = 0.0
        self._cond = threading.Condition(threading.Lock())

    @property
    def max_limit(self) -> int:
        return self._max_limit

    @property
    def current_limit(self) -> int:
        with self._cond:
            return self._current_limit

    @property
    def in_flight(self) -> int:
        with self._cond:
            return self._in_flight

    def acquire(self, blocking: bool = True, timeout: float | None = None) -> bool:
        deadline = None if timeout is None else time.monotonic() + max(0.0, timeout)
        with self._cond:
            while True:
                now = time.monotonic()
                cooldown_left = self._cooldown_until - now
                if self._in_flight < self._current_limit and cooldown_left <= 0:
                    self._in_flight += 1
                    return True
                if not blocking:
                    return False
                wait_for: float | None = None
                if deadline is not None:
                    remaining = deadline - now
                    if remaining <= 0:
                        return False
                    wait_for = remaining
                if cooldown_left > 0:
                    wait_for = cooldown_left if wait_for is None else min(wait_for, cooldown_left)
                self._cond.wait(timeout=wait_for)

    def release(self) -> None:
        with self._cond:
            if self._in_flight <= 0:
                raise ValueError("AdaptiveConcurrencyGate released too many times")
            self._in_flight -= 1
            self._cond.notify()

    def on_success(self) -> None:
        with self._cond:
            self._consecutive_successes += 1
            if (
                self._current_limit < self._max_limit
                and self._consecutive_successes >= self._recovery_threshold
            ):
                self._current_limit += 1
                self._consecutive_successes = 0
                self._cond.notify()

    def on_rate_limit(self, retry_after: float | None = None) -> None:
        with self._cond:
            self._consecutive_successes = 0
            next_limit = max(self._min_limit, self._current_limit // 2)
            self._current_limit = next_limit
            if retry_after is not None and retry_after > 0:
                bounded = min(float(retry_after), self._max_cooldown_seconds)
                self._cooldown_until = max(self._cooldown_until, time.monotonic() + bounded)

    def snapshot(self) -> dict[str, Any]:
        with self._cond:
            return {
                "max_limit": self._max_limit,
                "current_limit": self._current_limit,
                "in_flight": self._in_flight,
                "consecutive_successes": self._consecutive_successes,
            }
