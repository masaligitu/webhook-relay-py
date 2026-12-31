import pytest

from webhook_relay import (
    RetryPolicy,
    SignatureVerificationError,
    WebhookRelay,
    compute_signature,
    verify_signature,
)


def test_verify_signature_accepts_valid_and_prefixed_digest():
    payload = b'{"event":"payment.succeeded","id":"evt_1"}'
    ts = 1_700_000_000
    sig = compute_signature("whsec_test", payload, ts)

    assert verify_signature("whsec_test", payload, sig, ts, now=ts + 10) is True
    assert verify_signature("whsec_test", payload, f"sha256={sig}", ts, now=ts + 10) is True


def test_verify_signature_rejects_tampered_payload():
    ts = 1_700_000_000
    sig = compute_signature("whsec_test", b'{"amount":10}', ts)

    with pytest.raises(SignatureVerificationError, match="verification failed"):
        verify_signature("whsec_test", b'{"amount":999}', sig, ts, now=ts + 1)


def test_verify_signature_rejects_stale_timestamp():
    payload = b'{"ok":true}'
    ts = 1_700_000_000
    sig = compute_signature("whsec_test", payload, ts)

    with pytest.raises(SignatureVerificationError, match="tolerance"):
        verify_signature("whsec_test", payload, sig, ts, tolerance_seconds=300, now=ts + 301)


def test_relay_succeeds_after_transient_5xx_with_backoff():
    responses = [502, 503, 200]
    sleeps: list[float] = []

    def sender(url: str, payload: bytes) -> int:
        return responses.pop(0)

    relay = WebhookRelay(
        sender,
        policy=RetryPolicy(max_attempts=3, base_delay_seconds=0.5, backoff_factor=2.0),
        sleep=sleeps.append,
    )
    result = relay.deliver("evt_retry", "https://hooks.example.com/in", b"{}")

    assert result.delivered is True
    assert result.dead_lettered is False
    assert result.status_code == 200
    assert len(result.attempts) == 3
    assert sleeps == [0.5, 1.0]
    assert relay.dead_letters == []


def test_relay_does_not_retry_non_retryable_4xx_and_dead_letters():
    calls = 0

    def sender(url: str, payload: bytes) -> int:
        nonlocal calls
        calls += 1
        return 400

    relay = WebhookRelay(sender, policy=RetryPolicy(max_attempts=4, base_delay_seconds=0.0))
    result = relay.deliver("evt_400", "https://hooks.example.com/in", b"{}")

    assert calls == 1
    assert result.delivered is False
    assert result.dead_lettered is True
    assert len(relay.dead_letters) == 1
    assert relay.dead_letters[0].last_error == "HTTP 400"


def test_relay_dead_letters_after_exceptions_and_replays_when_recovered():
    fail_mode = True

    def sender(url: str, payload: bytes) -> int:
        if fail_mode:
            raise ConnectionError("remote unreachable")
        return 202

    relay = WebhookRelay(sender, policy=RetryPolicy(max_attempts=2, base_delay_seconds=0.0))
    initial = relay.deliver("evt_dlq", "https://hooks.example.com/in", b'{"n":1}')
    assert initial.dead_lettered is True
    assert len(relay.dead_letters) == 1

    fail_mode = False
    replayed = relay.replay_dead_letters()
    assert len(replayed) == 1
    assert replayed[0].delivered is True
    assert relay.dead_letters == []
