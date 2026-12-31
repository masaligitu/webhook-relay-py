# webhook-relay-py

[![CI](https://github.com/masaligitu/webhook-relay-py/actions/workflows/ci.yml/badge.svg)](https://github.com/masaligitu/webhook-relay-py/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-optional-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![License: MIT](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)

A lightweight Python webhook relay featuring **constant-time HMAC-SHA256 verification**, **timestamp replay protection**, **bounded exponential backoff retries**, a **dead-letter queue (DLQ) with replay**, and an optional **FastAPI** app factory.

---

## Delivery Flow

```mermaid
flowchart TD
    A["Incoming Webhook POST"] --> B["Verify HMAC-SHA256 + Timestamp Window"]
    B -- Invalid / Stale --> C["401 Unauthorized"]
    B -- Valid --> D["Attempt Delivery (1..max_attempts)"]
    D -- "2xx" --> E["Delivered"]
    D -- "4xx (except 408/429)" --> F["Dead-Letter Queue (No Retry)"]
    D -- "5xx / 408 / 429 / Exception" --> G{"Attempts left?"}
    G -- Yes --> H["Exponential Backoff Sleep"]
    H --> D
    G -- No --> F
    F --> I["POST /dlq/replay when downstream recovers"]
```

---

## Usage

### 1. Core Signature Verification & Relay (Zero Runtime Dependencies)

```python
import time
from webhook_relay import (
    RetryPolicy,
    WebhookRelay,
    compute_signature,
    verify_signature,
)

payload = b'{"event":"payment.succeeded"}'
ts = int(time.time())
signature = compute_signature("whsec_example", payload, ts)

# Raises SignatureVerificationError on mismatch or stale timestamp (>300s)
verify_signature("whsec_example", payload, f"sha256={signature}", ts)

relay = WebhookRelay(
    sender=lambda url, body: 200,  # replace with httpx/requests call
    policy=RetryPolicy(max_attempts=3, base_delay_seconds=0.5, backoff_factor=2.0),
)
result = relay.deliver("evt_001", "https://downstream.example.com/hook", payload)
print(result.delivered, result.dead_lettered)
```

### 2. Optional FastAPI Server

Install with FastAPI support:

```bash
pip install -e ".[api]"
```

Routes exposed by `create_app(...)`:
- `GET /health` — liveness check.
- `POST /webhook` — validates `X-Webhook-Timestamp` and `X-Webhook-Signature`, then relays payload.
- `GET /dlq` — inspects dead-lettered events.
- `POST /dlq/replay` — retries all dead-lettered events after downstream recovery.

---

## Running Tests

```bash
pip install -e ".[api,dev]"
pytest -v
```

`9` tests cover HMAC verification, `sha256=` prefix handling, tampered payloads, stale replay windows, transient `5xx` exponential backoff, non-retryable `4xx` handling, exception dead-lettering, DLQ replay, and FastAPI endpoints.

---

## Known Limitations

- The default DLQ lives in memory for simplicity. For multi-worker deployments, back it with PostgreSQL, Redis, or SQS.
- Signature verification assumes raw request bytes before JSON re-serialization.

---

## Author & Contact

- **Author:** Ali Furqon (`@masaligitu`)
- **Verified AI & Cloud Credentials:** [certificate.masali.dev](https://certificate.masali.dev)
- **Email:** `masali.dev91@gmail.com`

## License

MIT (c) Ali Furqon (`@masaligitu`)
