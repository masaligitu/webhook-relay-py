"""Optional FastAPI app factory for receiving verified webhooks and replaying DLQ items."""

import time

from .relay import WebhookRelay
from .signature import SignatureVerificationError, verify_signature


def create_app(
    *,
    signing_secret: str,
    target_url: str,
    relay: WebhookRelay,
    tolerance_seconds: int = 300,
):
    """Create a FastAPI application exposing `/health`, `/webhook`, and `/dlq` routes."""
    from fastapi import FastAPI, Header, HTTPException, Request

    app = FastAPI(
        title="webhook-relay-py",
        version="1.0.0",
        description="Verified webhook relay with HMAC-SHA256 checking, retries, and DLQ.",
    )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/webhook")
    async def receive_webhook(
        request: Request,
        x_webhook_signature: str = Header(default=""),
        x_webhook_timestamp: str = Header(default=""),
        x_event_id: str = Header(default=""),
    ) -> dict[str, object]:
        body = await request.body()
        try:
            timestamp = int(x_webhook_timestamp)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid X-Webhook-Timestamp header.") from exc

        try:
            verify_signature(
                signing_secret,
                body,
                x_webhook_signature,
                timestamp,
                tolerance_seconds=tolerance_seconds,
                now=time.time(),
            )
        except SignatureVerificationError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

        event_id = x_event_id or f"evt_{timestamp}"
        result = relay.deliver(event_id, target_url, body)
        return {
            "event_id": result.event_id,
            "delivered": result.delivered,
            "dead_lettered": result.dead_lettered,
            "status_code": result.status_code,
            "attempts": len(result.attempts),
        }

    @app.get("/dlq")
    async def list_dlq() -> dict[str, object]:
        items = [
            {
                "event_id": entry.event_id,
                "target_url": entry.target_url,
                "attempts": len(entry.attempts),
                "last_error": entry.last_error,
                "failed_at": entry.failed_at,
            }
            for entry in relay.dead_letters
        ]
        return {"count": len(items), "items": items}

    @app.post("/dlq/replay")
    async def replay_dlq() -> dict[str, object]:
        results = relay.replay_dead_letters()
        return {
            "replayed": len(results),
            "delivered": sum(1 for r in results if r.delivered),
            "remaining_dlq": len(relay.dead_letters),
        }

    return app
