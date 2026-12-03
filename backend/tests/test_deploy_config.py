from __future__ import annotations

import pytest

from app.config import _paper_automation_worker_enabled, normalize_database_url


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("postgres://u:p@host/db?sslmode=require", "postgresql+psycopg://u:p@host/db?sslmode=require"),
        ("postgresql://u:p@host/db", "postgresql+psycopg://u:p@host/db"),
        ("postgresql+psycopg://u:p@host/db", "postgresql+psycopg://u:p@host/db"),
        ("sqlite:///tmp/x.db", "sqlite:///tmp/x.db"),
        ("  postgres://u:p@host/db  ", "postgresql+psycopg://u:p@host/db"),
    ],
)
def test_normalize_database_url(raw: str, expected: str) -> None:
    assert normalize_database_url(raw) == expected


def test_vercel_forces_paper_automation_to_manual_cycles(monkeypatch) -> None:
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("PAPER_AUTOMATION_WORKER_ENABLED", raising=False)
    assert _paper_automation_worker_enabled() is True
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("PAPER_AUTOMATION_WORKER_ENABLED", "true")
    assert _paper_automation_worker_enabled() is False


def test_vercel_entrypoint_exposes_asgi_app() -> None:
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "api" / "index.py"
    spec = importlib.util.spec_from_file_location("vercel_entry", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.app.title == "Abutron Research API"
