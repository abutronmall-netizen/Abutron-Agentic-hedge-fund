from __future__ import annotations

import os
import tempfile
from pathlib import Path

TEST_DIR = Path(tempfile.mkdtemp(prefix="abutron-tests-"))
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL", f"sqlite:///{TEST_DIR / 'test.db'}")
os.environ["DATA_PROVIDER"] = "fixture"
os.environ["AGENT_PROVIDER"] = "deterministic"
os.environ["AGENT_STEP_DELAY_SECONDS"] = "0"
os.environ["ABUTRON_RESEARCHER_KEY"] = ""
os.environ["ABUTRON_ADMIN_KEY"] = ""
os.environ["SCHEDULER_ENABLED"] = "false"
os.environ["WORKER_ENABLED"] = "false"
os.environ["JOB_INLINE_EXECUTION"] = "true"
os.environ["PAPER_AUTOMATION_WORKER_ENABLED"] = "false"

import pytest
from fastapi.testclient import TestClient

from app.db import Base, engine
from app.main import app


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    with TestClient(app) as test_client:
        yield test_client
    Base.metadata.drop_all(bind=engine)
