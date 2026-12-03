from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Annotated
from uuid import uuid4

import jwt
from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .models import AuthSession, User

ROLE_LEVEL = {"viewer": 1, "analyst": 2, "researcher": 2, "approver": 3, "admin": 4}


@dataclass(frozen=True)
class Identity:
    actor: str
    role: str


def current_identity(x_api_key: str | None = Header(None)) -> Identity:
    """Compatibility dependency for API-key-only deployments and older clients."""
    if settings.auth_mode == "oidc":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Use CurrentUser bearer authentication in OIDC mode")
    if settings.researcher_api_key or settings.admin_api_key:
        if x_api_key == settings.admin_api_key and settings.admin_api_key:
            return Identity("local-admin", "admin")
        if x_api_key == settings.researcher_api_key and settings.researcher_api_key:
            return Identity("local-researcher", "researcher")
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or missing API key")
    return Identity("local-admin", "admin")


def require_researcher(identity: Identity = Depends(current_identity)) -> Identity:
    return identity


def require_admin(identity: Identity = Depends(current_identity)) -> Identity:
    if identity.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administrator role required")
    return identity


def _ensure_user(db: Session, user_id: str, email: str, role: str, workspace: str) -> User:
    db.execute(text("INSERT INTO users (id, email, role, workspace, created_at) VALUES (:id, :email, :role, :workspace, :created_at) ON CONFLICT(id) DO NOTHING"), {"id": user_id, "email": email, "role": role, "workspace": workspace, "created_at": datetime.now(timezone.utc)})
    db.commit()
    return db.get(User, user_id)  # type: ignore[return-value]


def resolve_oidc(token: str, db: Session) -> tuple[User, AuthSession]:
    if not settings.oidc_jwks_url:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "OIDC JWKS endpoint is not configured")
    try:
        signing_key = jwt.PyJWKClient(settings.oidc_jwks_url, timeout=settings.http_timeout_seconds).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            audience=settings.oidc_audience or None,
            issuer=settings.oidc_issuer,
            algorithms=["RS256", "ES256"],
            options={"require": ["exp", "iat", "sub"], "verify_aud": bool(settings.oidc_audience)},
        )
    except (jwt.PyJWTError, ValueError) as error:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, f"OIDC validation failed: {error}") from error
    workspace = str(claims.get(settings.oidc_workspace_claim) or "")
    groups = claims.get(settings.oidc_groups_claim) or []
    if not isinstance(groups, list) or not workspace or (settings.oidc_workspace_allowlist and workspace not in settings.oidc_workspace_allowlist):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "The token does not grant an allowed workspace")
    role_groups = {
        settings.oidc_admin_group: "admin", "abutron-approvers": "approver",
        settings.oidc_researcher_group: "analyst", "abutron-viewers": "viewer",
        "admin": "admin", "approver": "approver", "analyst": "analyst", "viewer": "viewer",
    }
    assigned_roles = {role_groups[group] for group in groups if group in role_groups}
    role = max(assigned_roles, key=lambda item: ROLE_LEVEL[item]) if assigned_roles else None
    if role is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No Abutron role group is present")
    subject = str(claims["sub"])
    user = _ensure_user(db, subject, str(claims.get("email", "")), role, workspace)
    user.role = role
    user.workspace = workspace
    user.email = str(claims.get("email", user.email))
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    session = db.query(AuthSession).filter(AuthSession.token_hash == token_hash).first()
    if session is None:
        now = datetime.now(timezone.utc)
        db.execute(text("INSERT INTO auth_sessions (id, state_hash, token_hash, user_id, code_verifier, actor, role, workspace, revoked_at, expires_at, created_at) VALUES (:id, NULL, :token_hash, :user_id, '', '', :role, :workspace, NULL, :expires_at, :created_at) ON CONFLICT(token_hash) DO NOTHING"), {"id": f"session_{uuid4().hex}", "token_hash": token_hash, "user_id": subject, "role": role, "workspace": workspace, "expires_at": datetime.fromtimestamp(int(claims["exp"]), timezone.utc), "created_at": now})
        session = db.query(AuthSession).filter(AuthSession.token_hash == token_hash).one()
    elif (session.expires_at if session.expires_at.tzinfo else session.expires_at.replace(tzinfo=timezone.utc)) <= datetime.now(timezone.utc) or session.revoked_at:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "OIDC session is expired or revoked")
    db.commit()
    return user, session


def _demo_user(db: Session, role: str, workspace: str) -> User:
    return _ensure_user(db, f"demo:{role}:{workspace}", "", role, workspace)


def authenticate(request: Request, db: Session = Depends(get_db), authorization: str | None = Header(None)) -> User:
    if settings.auth_mode == "oidc":
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "OIDC bearer token required")
        user, _ = resolve_oidc(authorization[7:], db)
        request.state.workspace = user.workspace
        if request.method in {"GET", "HEAD"}:
            check_rate_limit(db, user, "read")
        return user
    supplied_key = request.headers.get("X-API-Key")
    default_role = "admin"
    if settings.researcher_api_key or settings.admin_api_key or settings.api_key:
        valid_admin = supplied_key and supplied_key in {key for key in (settings.admin_api_key, settings.api_key) if key}
        valid_researcher = supplied_key and supplied_key == settings.researcher_api_key and settings.researcher_api_key
        bearer_valid = authorization == f"Bearer {settings.api_key}" and settings.api_key
        if not (valid_admin or valid_researcher or bearer_valid):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or missing API key")
        if valid_researcher and not (valid_admin or bearer_valid):
            default_role = "researcher"
    workspace = request.headers.get("X-Workspace", settings.default_workspace)
    if settings.oidc_workspace_allowlist and workspace not in settings.oidc_workspace_allowlist:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Unknown workspace")
    role = default_role if (settings.researcher_api_key or settings.admin_api_key or settings.api_key) else request.headers.get("X-Demo-Role", default_role)
    if role not in ROLE_LEVEL:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Unknown role")
    request.state.workspace = workspace
    user = _demo_user(db, role, workspace)
    if request.method in {"GET", "HEAD"}:
        check_rate_limit(db, user, "read")
    return user


CurrentUser = Annotated[User, Depends(authenticate)]


def authorize(user: User, required: str) -> None:
    if ROLE_LEVEL.get(user.role, 0) < ROLE_LEVEL[required]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"{required.title()} role or higher required")


def check_rate_limit(db: Session, user: User, endpoint: str) -> None:
    if endpoint == "research":
        limit, period = settings.research_rate_limit, 3600
    elif endpoint == "read":
        limit, period = settings.rate_limit_read_per_minute, 60
    elif endpoint == "write":
        limit, period = settings.rate_limit_write_per_minute, 60
    else:
        limit, period = settings.api_rate_limit_per_minute, 60
    if limit <= 0:
        return
    now = datetime.now(timezone.utc)
    window = int(now.timestamp() // period)
    subject = f"{user.workspace}:{user.id}"
    bucket_id = hashlib.sha256(f"{subject}:{endpoint}:{window}".encode()).hexdigest()
    subject_hash = hashlib.sha256(subject.encode()).hexdigest()
    window_start = datetime.fromtimestamp(window * period, timezone.utc)
    # One atomic statement on both supported databases. Concurrent requests must
    # never race a SELECT-then-INSERT into a uniqueness error or lose increments.
    count = db.execute(
        text("INSERT INTO rate_limit_buckets (id, subject, endpoint, window_start, count) VALUES (:id, :subject, :endpoint, :window_start, 1) ON CONFLICT(id) DO UPDATE SET count = rate_limit_buckets.count + 1 RETURNING count"),
        {"id": bucket_id, "subject": subject_hash, "endpoint": endpoint, "window_start": window_start},
    ).scalar_one()
    db.commit()
    if count > limit:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, f"{endpoint} rate limit exceeded", headers={"Retry-After": str(period - int(now.timestamp()) % period)})
