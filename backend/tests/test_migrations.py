from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from app.audit import GENESIS_HASH, verify_audit_chain


def config_for(url: str) -> Config:
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    return config


def test_fresh_migration_matches_models(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'fresh.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = config_for(url)
    command.upgrade(config, "head")
    command.check(config)
    names = inspect(create_engine(url)).get_table_names()
    assert {"research_jobs", "run_comparisons", "provider_cache", "users", "audit_exports"}.issubset(names)


def test_legacy_upgrade_preserves_hash_v1_and_requeues_work(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'legacy.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = config_for(url)
    command.upgrade(config, "ee94eb0eaaeb")
    engine = create_engine(url)
    created = datetime(2026, 1, 1, tzinfo=timezone.utc)
    body = {"event_type": "legacy.event", "actor": "test", "run_id": None, "payload": {}, "previous_hash": GENESIS_HASH, "created_at": created.isoformat()}
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO research_runs (id,ticker,objective,status,provider,model,data_snapshot,report,cost_usd,created_at) VALUES ('run_legacy','NVDA','Legacy','running','deterministic','model','', '{}',0,CURRENT_TIMESTAMP)"))
        connection.execute(text("INSERT INTO agent_outputs (run_id,role,display_name,status,stance,confidence,summary,source_ids,tool_trace,model,input_tokens,output_tokens) VALUES ('run_legacy','fundamental','Fundamental','running','',0,'partial','[]','[]','model',0,0)"))
        connection.execute(text("INSERT INTO paper_positions (symbol,name,quantity,average_price,reference_price,day_change_pct,beta,signal,tags,updated_at) VALUES ('NVDA','NVIDIA',10,100,100,0,1,'Neutral','[]',CURRENT_TIMESTAMP)"))
        connection.execute(text("INSERT INTO risk_policies (id,max_drawdown,max_position,max_daily_loss,min_sharpe,require_oos,cost_stress,demo_only,strategies_paused,version,updated_by,updated_at) VALUES ('default',12,5,2,.8,1,1,1,0,1,'test',CURRENT_TIMESTAMP)"))
        connection.execute(text("INSERT INTO audit_events (event_type,actor,payload,previous_hash,event_hash,created_at) VALUES ('legacy.event','test','{}',:previous,:digest,:created)"), {"previous": GENESIS_HASH, "digest": digest, "created": created})
    command.upgrade(config, "head")
    command.check(config)
    with Session(engine) as db:
        assert verify_audit_chain(db)
        assert db.execute(text("SELECT workspace,hash_version FROM audit_events")).one() == ("alpha-lab", 1)
        assert db.execute(text("SELECT status FROM research_jobs WHERE run_id='run_legacy'")).scalar_one() == "queued"
        assert db.execute(text("SELECT status,summary FROM agent_outputs WHERE run_id='run_legacy'")).one() == ("queued", "")
        assert db.execute(text("SELECT id,workspace FROM paper_positions")).one() == ("legacy_NVDA", "alpha-lab")
        assert db.execute(text("SELECT id FROM risk_policies")).scalar_one() == "alpha-lab"
    # A v2 chain cannot be downgraded without invalidating its hashes.
    with engine.begin() as connection:
        connection.execute(text("UPDATE research_runs SET status='succeeded' WHERE id='run_legacy'"))
        connection.execute(text("INSERT INTO audit_events (event_type,workspace,actor,payload,previous_hash,event_hash,hash_version,created_at) VALUES ('v2.event','alpha-lab','test','{}',:previous,:digest,2,CURRENT_TIMESTAMP)"), {"previous": digest, "digest": "b" * 64})
    with pytest.raises(RuntimeError, match="Cannot downgrade"):
        command.downgrade(config, "ee94eb0eaaeb")
