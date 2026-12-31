"""HMAC-SHA256 webhook signing and constant-time verification with replay window."""

from __future__ import annotations

import hashlib
import hmac
import time


class SignatureVerificationError(ValueError):
    """Raised when a webhook signature is missing, malformed, stale, or invalid."""


def compute_signature(secret: str, payload: bytes, timestamp: int) -> str:
    """Compute a deterministic HMAC-SHA256 hex digest bound to the request timestamp."""
    if not secret:
        raise ValueError("Webhook signing secret must not be empty.")
    signed_content = f"{timestamp}.".encode("utf-8") + payload
    return hmac.new(secret.encode("utf-8"), signed_content, hashlib.sha256).hexdigest()


def verify_signature(
    secret: str,
    payload: bytes,
    signature: str,
    timestamp: int,
    *,
    tolerance_seconds: int = 300,
    now: float | None = None,
) -> bool:
    """Verify HMAC-SHA256 signature in constant time and reject stale/future timestamps.

    Raises:
        SignatureVerificationError: If signature is invalid or timestamp exceeds tolerance.
    """
    if not signature:
        raise SignatureVerificationError("Missing webhook signature.")

    current_time = time.time() if now is None else now
    if abs(current_time - timestamp) > tolerance_seconds:
        raise SignatureVerificationError(
            f"Webhook timestamp outside allowed tolerance ({tolerance_seconds}s)."
        )

    expected = compute_signature(secret, payload, timestamp)
    normalized = signature.strip()
    if normalized.startswith("sha256="):
        normalized = normalized[len("sha256=") :]

    if not hmac.compare_digest(expected, normalized):
        raise SignatureVerificationError("Webhook signature verification failed.")

    return True
