import time

import pytest

fastapi = pytest.importorskip("fastapi")
httpx = pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

from webhook_relay import RetryPolicy, WebhookRelay, compute_signature  # noqa: E402
from webhook_relay.app import create_app  # noqa: E402


def _make_client(sender):
    relay = WebhookRelay(sender, policy=RetryPolicy(max_attempts=2, base_delay_seconds=0.0))
    app = create_app(
        signing_secret="whsec_api_test",
        target_url="https://downstream.example.com/hook",
        relay=relay,
    )
    return TestClient(app), relay


def test_health_endpoint():
    client, _ = _make_client(lambda url, body: 200)
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_webhook_rejects_invalid_signature():
    client, _ = _make_client(lambda url, body: 200)
    ts = int(time.time())
    res = client.post(
        "/webhook",
        content=b'{"event":"paid"}',
        headers={"X-Webhook-Timestamp": str(ts), "X-Webhook-Signature": "deadbeef"},
    )
    assert res.status_code == 401


def test_webhook_accepts_valid_signature_and_handles_dlq_replay():
    should_fail = True

    def sender(url: str, body: bytes) -> int:
        return 503 if should_fail else 200

    client, _ = _make_client(sender)
    payload = b'{"event":"order.created"}'
    ts = int(time.time())
    sig = compute_signature("whsec_api_test", payload, ts)

    first = client.post(
        "/webhook",
        content=payload,
        headers={
            "X-Webhook-Timestamp": str(ts),
            "X-Webhook-Signature": f"sha256={sig}",
            "X-Event-Id": "evt_100",
        },
    )
    assert first.status_code == 200
    assert first.json()["dead_lettered"] is True

    dlq = client.get("/dlq")
    assert dlq.json()["count"] == 1

    should_fail = False
    replay = client.post("/dlq/replay")
    assert replay.status_code == 200
    assert replay.json() == {"replayed": 1, "delivered": 1, "remaining_dlq": 0}
