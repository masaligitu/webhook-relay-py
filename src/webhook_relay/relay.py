"""Webhook delivery engine with exponential backoff retries and dead-letter queue."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass(frozen=True)
class RetryPolicy:
    """Controls retry attempts and exponential backoff timing."""

    max_attempts: int = 3
    base_delay_seconds: float = 0.5
    max_delay_seconds: float = 30.0
    backoff_factor: float = 2.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1.")
        if self.base_delay_seconds < 0:
            raise ValueError("base_delay_seconds must be non-negative.")

    def delay_for_attempt(self, attempt_number: int) -> float:
        """Return backoff delay (seconds) after a failed 1-indexed attempt."""
        delay = self.base_delay_seconds * (self.backoff_factor ** max(0, attempt_number - 1))
        return min(delay, self.max_delay_seconds)


@dataclass(frozen=True)
class DeliveryAttempt:
    attempt: int
    status_code: int | None
    error: str | None = None
    delay_after_seconds: float = 0.0


@dataclass(frozen=True)
class DeadLetterEntry:
    event_id: str
    target_url: str
    payload: bytes
    attempts: list[DeliveryAttempt]
    failed_at: float
    last_error: str


@dataclass(frozen=True)
class DeliveryResult:
    event_id: str
    delivered: bool
    status_code: int | None
    attempts: list[DeliveryAttempt] = field(default_factory=list)
    dead_lettered: bool = False


SenderFn = Callable[[str, bytes], int]
SleepFn = Callable[[float], None]


class WebhookRelay:
    """Deliver verified webhook payloads with bounded retries and an in-memory DLQ."""

    def __init__(
        self,
        sender: SenderFn,
        *,
        policy: RetryPolicy | None = None,
        sleep: SleepFn | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._sender = sender
        self._policy = policy or RetryPolicy()
        self._sleep = sleep or time.sleep
        self._clock = clock or time.time
        self._dead_letters: list[DeadLetterEntry] = []

    @property
    def dead_letters(self) -> list[DeadLetterEntry]:
        return list(self._dead_letters)

    def deliver(self, event_id: str, target_url: str, payload: bytes) -> DeliveryResult:
        attempts: list[DeliveryAttempt] = []
        last_error = "Delivery failed"
        last_status: int | None = None

        for attempt in range(1, self._policy.max_attempts + 1):
            try:
                status_code = self._sender(target_url, payload)
                last_status = status_code
                if 200 <= status_code < 300:
                    attempts.append(DeliveryAttempt(attempt=attempt, status_code=status_code))
                    return DeliveryResult(
                        event_id=event_id,
                        delivered=True,
                        status_code=status_code,
                        attempts=attempts,
                    )
                last_error = f"HTTP {status_code}"
                # Do not retry client errors (4xx) other than 408 / 429.
                if 400 <= status_code < 500 and status_code not in (408, 429):
                    attempts.append(
                        DeliveryAttempt(attempt=attempt, status_code=status_code, error=last_error)
                    )
                    break
            except Exception as exc:  # noqa: BLE001
                last_status = None
                last_error = str(exc)

            is_last = attempt == self._policy.max_attempts
            delay = 0.0 if is_last else self._policy.delay_for_attempt(attempt)
            attempts.append(
                DeliveryAttempt(
                    attempt=attempt,
                    status_code=last_status,
                    error=last_error,
                    delay_after_seconds=delay,
                )
            )
            if delay > 0:
                self._sleep(delay)

        self._dead_letters.append(
            DeadLetterEntry(
                event_id=event_id,
                target_url=target_url,
                payload=payload,
                attempts=attempts,
                failed_at=self._clock(),
                last_error=last_error,
            )
        )
        return DeliveryResult(
            event_id=event_id,
            delivered=False,
            status_code=last_status,
            attempts=attempts,
            dead_lettered=True,
        )

    def replay_dead_letters(self) -> list[DeliveryResult]:
        """Attempt to re-deliver and clear successfully delivered entries from the DLQ."""
        pending = self._dead_letters
        self._dead_letters = []
        results: list[DeliveryResult] = []
        for entry in pending:
            results.append(self.deliver(entry.event_id, entry.target_url, entry.payload))
        return results
