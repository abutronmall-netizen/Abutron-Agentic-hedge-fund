from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError

from app.audit import append_audit, verify_audit_chain
from app.db import SessionLocal
from app.models import AuditEvent


def test_audit_events_reject_mutation_at_orm_and_database_layers(client):
    client.get("/api/v1/health")
    db = SessionLocal()
    try:
        event = db.query(AuditEvent).first()
        with pytest.raises(PermissionError):
            event.actor = "tampered"
            db.flush()
        db.rollback()
        with pytest.raises(DatabaseError):
            db.execute(text("UPDATE audit_events SET actor = 'tampered' WHERE id = :id"), {"id": event.id})
        db.rollback()
        assert verify_audit_chain(db)
    finally:
        db.close()


def test_concurrent_audit_writes_keep_one_valid_chain(client):
    def write_event(index: int) -> None:
        db = SessionLocal()
        try:
            append_audit(db, "test.concurrent", f"tester-{index}", payload={"index": index})
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=5) as executor:
        list(executor.map(write_event, range(10)))
    db = SessionLocal()
    try:
        assert verify_audit_chain(db)
        hashes = [event.event_hash for event in db.query(AuditEvent).all()]
        assert len(hashes) == len(set(hashes))
    finally:
        db.close()
