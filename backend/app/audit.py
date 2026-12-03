from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from .config import settings
from .models import AuditEvent

_AUDIT_LOCK = threading.Lock()
GENESIS_HASH = "0" * 64


def _canonical(value: dict) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _lock_chain(db: Session) -> None:
    if db.bind and db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(724198231)"))


def append_audit(db: Session, event_type: str, actor: str, run_id: str | None = None, payload: dict | None = None, workspace: str | None = None) -> AuditEvent:
    if workspace is None and run_id:
        from .models import BacktestRecord, PaperOrder, ResearchRun
        for model in (ResearchRun, PaperOrder, BacktestRecord):
            entity = db.get(model, run_id)
            if entity is not None:
                workspace = entity.workspace
                break
    workspace = workspace or settings.default_workspace
    # PostgreSQL holds the advisory lock through commit. The process lock also
    # serializes SQLite development writes. Each event is committed immediately,
    # so another session can never calculate from an uncommitted chain tip.
    with _AUDIT_LOCK:
        _lock_chain(db)
        previous = db.query(AuditEvent).order_by(AuditEvent.id.desc()).first()
        previous_hash = previous.event_hash if previous else GENESIS_HASH
        created_at = datetime.now(timezone.utc)
        body = {
            "event_type": event_type,
            "workspace": workspace,
            "actor": actor,
            "run_id": run_id,
            "payload": payload or {},
            "previous_hash": previous_hash,
            "created_at": created_at.isoformat(),
        }
        event_hash = hashlib.sha256(_canonical(body).encode()).hexdigest()
        event = AuditEvent(
            event_type=event_type, workspace=workspace, actor=actor, run_id=run_id, payload=payload or {},
            previous_hash=previous_hash, created_at=created_at, event_hash=event_hash, hash_version=2,
        )
        db.add(event)
        db.commit()
        return event


def verify_audit_chain(db: Session) -> bool:
    with _AUDIT_LOCK:
        events = db.query(AuditEvent).order_by(AuditEvent.id.asc()).all()
        expected_previous = GENESIS_HASH
        for event in events:
            created_at = event.created_at if event.created_at.tzinfo else event.created_at.replace(tzinfo=timezone.utc)
            body = {
                "event_type": event.event_type,
                **({"workspace": event.workspace} if event.hash_version >= 2 else {}),
                "actor": event.actor,
                "run_id": event.run_id,
                "payload": event.payload,
                "previous_hash": event.previous_hash,
                "created_at": created_at.isoformat(),
            }
            if event.previous_hash != expected_previous or hashlib.sha256(_canonical(body).encode()).hexdigest() != event.event_hash:
                return False
            expected_previous = event.event_hash
        return True
