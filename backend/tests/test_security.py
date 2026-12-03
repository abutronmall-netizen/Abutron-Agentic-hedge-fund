from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.config import settings
from app.security import current_identity


def test_api_keys_are_optional_locally_and_enforced_when_configured():
    original_mode = settings.auth_mode
    try:
        assert current_identity(None).role == "admin"
        object.__setattr__(settings, "researcher_api_key", "research-secret")
        object.__setattr__(settings, "admin_api_key", "admin-secret")
        with pytest.raises(HTTPException):
            current_identity(None)
        assert current_identity("research-secret").role == "researcher"
        assert current_identity("admin-secret").role == "admin"
        object.__setattr__(settings, "auth_mode", "oidc")
        with pytest.raises(HTTPException) as denied:
            current_identity("admin-secret")
        assert denied.value.status_code == 401
    finally:
        object.__setattr__(settings, "researcher_api_key", "")
        object.__setattr__(settings, "admin_api_key", "")
        object.__setattr__(settings, "auth_mode", original_mode)
