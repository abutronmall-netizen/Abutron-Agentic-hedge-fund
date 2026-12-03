"""Vercel Python Function entrypoint.

Vercel serves the Vite build as static files and routes /api/*, /metrics and the
FastAPI docs to this ASGI app (see vercel.json). Run research jobs inline on this
platform (JOB_INLINE_EXECUTION=true, WORKER_ENABLED=false): there is no
long-running worker process on serverless functions.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.main import app  # noqa: F401
