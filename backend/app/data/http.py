from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime, timedelta, timezone

import httpx

from ..config import settings
from ..db import SessionLocal
from ..models import ProviderCache


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _cached_response(row: ProviderCache, cache_status: str) -> httpx.Response:
    response = httpx.Response(200, content=row.body.encode(), headers={"Content-Type": row.content_type, "X-Abutron-Cache": cache_status, "X-Abutron-Fetched-At": _aware(row.fetched_at).isoformat()})
    return response


def get_cached(url: str) -> tuple[ProviderCache | None, ProviderCache | None]:
    db = SessionLocal()
    try:
        row = db.get(ProviderCache, hashlib.sha256(url.encode()).hexdigest())
        if row is None:
            return None, None
        now = datetime.now(timezone.utc)
        fresh = row if _aware(row.expires_at) > now else None
        stale = row if now - _aware(row.fetched_at) <= timedelta(seconds=settings.provider_stale_if_error_seconds) else None
        # Detached value objects are safe after the short cache session closes.
        if row:
            db.expunge(row)
        return fresh, stale
    finally:
        db.close()


def store_cached(url: str, response: httpx.Response) -> None:
    if len(response.content) > 25_000_000:
        raise RuntimeError("Provider response exceeds the 25 MB cache safety limit")
    now = datetime.now(timezone.utc)
    db = SessionLocal()
    try:
        key = hashlib.sha256(url.encode()).hexdigest()
        row = db.get(ProviderCache, key)
        if row is None:
            row = ProviderCache(key=key, url=url, body=response.text, content_type=response.headers.get("Content-Type", "application/octet-stream"), fetched_at=now, expires_at=now + timedelta(seconds=settings.provider_cache_ttl_seconds))
            db.add(row)
        else:
            row.body = response.text
            row.content_type = response.headers.get("Content-Type", "application/octet-stream")
            row.fetched_at = now
            row.expires_at = now + timedelta(seconds=settings.provider_cache_ttl_seconds)
        db.commit()
    finally:
        db.close()


async def request_with_cache(client: httpx.AsyncClient | None, url: str, headers: dict[str, str]) -> httpx.Response:
    fresh, stale = get_cached(url)
    if fresh is not None:
        return _cached_response(fresh, "hit")
    last_error: Exception | None = None
    for attempt in range(max(1, settings.provider_max_attempts)):
        try:
            if client is not None:
                response = await client.get(url, headers=headers)
            else:
                async with httpx.AsyncClient(timeout=settings.http_timeout_seconds, follow_redirects=True) as owned:
                    response = await owned.get(url, headers=headers)
            response.raise_for_status()
            store_cached(url, response)
            response.headers["X-Abutron-Cache"] = "miss"
            response.headers["X-Abutron-Fetched-At"] = datetime.now(timezone.utc).isoformat()
            return response
        except (httpx.HTTPError, ValueError, RuntimeError) as error:
            last_error = error
            if attempt + 1 < max(1, settings.provider_max_attempts) and (not isinstance(error, httpx.HTTPStatusError) or error.response.status_code in {408, 425, 429} or error.response.status_code >= 500):
                await asyncio.sleep(min(2.0, 0.2 * 2**attempt))
                continue
            break
    if stale is not None:
        return _cached_response(stale, "stale-if-error")
    raise RuntimeError(f"Provider request failed after retries: {last_error}") from last_error
