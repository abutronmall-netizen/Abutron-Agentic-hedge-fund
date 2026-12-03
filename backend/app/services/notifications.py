from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal
from ..models import Notification


def notify(db: Session, workspace: str, event_type: str, title: str, body: str, run_id: str | None = None, payload: dict | None = None) -> None:
    now = datetime.now(timezone.utc)
    db.add(Notification(workspace=workspace, event_type=event_type, title=title, body=body, run_id=run_id, payload=payload or {}, channel="in_app", status="delivered", delivered_at=now))
    if settings.notification_webhook_url:
        db.add(Notification(workspace=workspace, event_type=event_type, title=title, body=body, run_id=run_id, payload=payload or {}, channel="webhook", status="pending", available_at=now))


def serialize_notification(item: Notification) -> dict:
    return {"id": item.id, "eventType": item.event_type, "title": item.title, "body": item.body, "runId": item.run_id, "payload": item.payload, "channel": item.channel, "status": item.status, "readAt": item.read_at, "createdAt": item.created_at, "lastError": item.last_error}


async def deliver_pending_notifications(client: httpx.AsyncClient | None = None) -> int:
    if not settings.notification_webhook_url:
        return 0
    db = SessionLocal()
    delivered = 0
    try:
        now = datetime.now(timezone.utc)
        items = db.query(Notification).filter(Notification.channel == "webhook", Notification.status == "pending", Notification.available_at <= now).order_by(Notification.id).limit(20).all()
        owns_client = client is None
        http = client or httpx.AsyncClient(timeout=10)
        try:
            for item in items:
                body = json.dumps({"id": item.id, "event_type": item.event_type, "title": item.title, "body": item.body, "run_id": item.run_id, "workspace": item.workspace, "payload": item.payload, "created_at": item.created_at.isoformat()}, separators=(",", ":"), default=str)
                signature = hmac.new(settings.notification_webhook_secret.encode(), body.encode(), hashlib.sha256).hexdigest()
                item.attempts += 1
                try:
                    response = await http.post(settings.notification_webhook_url, content=body, headers={"Content-Type": "application/json", "X-Abutron-Signature-256": f"sha256={signature}", "X-Abutron-Event": item.event_type})
                    response.raise_for_status()
                    item.status = "delivered"
                    item.delivered_at = datetime.now(timezone.utc)
                    item.last_error = None
                    delivered += 1
                except Exception as error:
                    item.last_error = str(error)[:1000]
                    if item.attempts >= 5:
                        item.status = "failed"
                    else:
                        item.available_at = datetime.now(timezone.utc) + timedelta(seconds=min(300, 2 ** item.attempts))
                db.commit()
        finally:
            if owns_client:
                await http.aclose()
        return delivered
    finally:
        db.close()
