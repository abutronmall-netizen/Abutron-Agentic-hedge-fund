from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, HTTPException, status
from fastapi.security import APIKeyHeader

from .config import settings

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


@dataclass(frozen=True)
class Identity:
    actor: str
    role: str


def current_identity(api_key: str | None = Depends(api_key_header)) -> Identity:
    if settings.admin_api_key and api_key == settings.admin_api_key:
        return Identity(actor="workspace-admin", role="admin")
    if settings.researcher_api_key and api_key == settings.researcher_api_key:
        return Identity(actor="workspace-researcher", role="researcher")
    if not settings.admin_api_key and not settings.researcher_api_key:
        return Identity(actor="local-researcher", role="admin")
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="A valid X-API-Key is required")


def require_researcher(identity: Identity = Depends(current_identity)) -> Identity:
    if identity.role not in {"researcher", "admin"}:
        raise HTTPException(status_code=403, detail="Researcher permission required")
    return identity


def require_admin(identity: Identity = Depends(current_identity)) -> Identity:
    if identity.role != "admin":
        raise HTTPException(status_code=403, detail="Admin approval permission required")
    return identity
