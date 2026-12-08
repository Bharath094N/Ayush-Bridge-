"""
Official WHO ICD-11 REST API v2 Integration Service for AYUSHBridge.

Follows official WHO ICD-11 API v2 specification:
- OAuth 2.0 Client Credentials token endpoint: https://icdaccessmanagement.who.int/connect/token
  (scope=icdapi_access, grant_type=client_credentials, HTTP Basic Auth)
- Mandatory API v2 headers: Authorization Bearer, API-Version: v2, Accept-Language: en
- Linearization MMS search & codeinfo endpoints: https://id.who.int/icd/release/11/{releaseId}/mms/...
- Features: Token expiry caching, TTL result cache, per-minute rate limiting, graceful offline SQLite fallback.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

import httpx

from backend.config import settings
from backend.data.healthcare_db import get_db_path

logger = logging.getLogger("ayushbridge.who_icd11")

_LOCK = threading.Lock()
_TOKEN_CACHE: Dict[str, Any] = {"access_token": None, "expires_at": 0.0}
_RESULT_CACHE: Dict[str, tuple[float, Dict[str, Any]]] = {}
_RESULT_TTL_SECONDS = 900.0
_RATE_TIMESTAMPS: List[float] = []
_MAX_CALLS_PER_MIN = 30


def reset_who_caches() -> None:
    """Clear token, result, and rate-limit caches (used in diagnostics/tests)."""
    with _LOCK:
        _TOKEN_CACHE["access_token"] = None
        _TOKEN_CACHE["expires_at"] = 0.0
        _RESULT_CACHE.clear()
        _RATE_TIMESTAMPS.clear()


def is_who_configured() -> bool:
    cid = (os.getenv("WHO_ICD11_CLIENT_ID") or settings.WHO_ICD11_CLIENT_ID or "").strip()
    csec = (os.getenv("WHO_ICD11_CLIENT_SECRET") or settings.WHO_ICD11_CLIENT_SECRET or "").strip()
    return bool(cid and csec)


def get_who_status() -> Dict[str, Any]:
    """Return non-secret WHO ICD-11 API configuration & readiness status."""
    configured = is_who_configured()
    return {
        "configured": configured,
        "api_version": "v2",
        "token_endpoint": settings.WHO_ICD11_TOKEN_URL,
        "api_base": settings.WHO_ICD11_API_BASE,
        "release_id": (os.getenv("WHO_ICD11_RELEASE_ID") or settings.WHO_ICD11_RELEASE_ID).strip(),
        "offline_fallback_ready": True,
        "message": (
            "WHO ICD-11 API v2 credentials configured."
            if configured
            else "WHO_ICD11_CLIENT_ID / WHO_ICD11_CLIENT_SECRET unset; using local SQLite ICD-11 TM2 & crosswalk fallback."
        ),
    }


def _check_rate_limit() -> bool:
    now = time.monotonic()
    with _LOCK:
        while _RATE_TIMESTAMPS and now - _RATE_TIMESTAMPS[0] > 60.0:
            _RATE_TIMESTAMPS.pop(0)
        if len(_RATE_TIMESTAMPS) >= _MAX_CALLS_PER_MIN:
            return False
        _RATE_TIMESTAMPS.append(now)
        return True


def _local_fallback_search(query: str, limit: int = 10) -> List[Dict[str, Any]]:
    con = sqlite3.connect(get_db_path())
    try:
        term = f"%{query.strip()}%"
        rows = con.execute(
            """
            SELECT code, title, COALESCE(definition, ''), COALESCE(module, 'TM2')
            FROM icd11_tm_concepts
            WHERE code LIKE ? OR title LIKE ? OR clean_title LIKE ? OR definition LIKE ?
            LIMIT ?
            """,
            (term, term, term, term, limit),
        ).fetchall()
        return [
            {
                "code": r[0],
                "title": r[1],
                "definition": r[2],
                "module": r[3],
                "source": "sqlite_offline_fallback",
                "uri": f"{settings.ICD11_TM2_SYSTEM_URI}/{r[0]}",
            }
            for r in rows
        ]
    finally:
        con.close()


def _local_fallback_lookup(code: str) -> Optional[Dict[str, Any]]:
    con = sqlite3.connect(get_db_path())
    try:
        clean = code.strip().upper()
        row = con.execute(
            """
            SELECT code, title, COALESCE(definition, ''), COALESCE(module, 'TM2'), COALESCE(url, '')
            FROM icd11_tm_concepts
            WHERE UPPER(code) = ?
            """,
            (clean,),
        ).fetchone()
        if not row:
            # Also check biomedical codes in concept_mappings
            m_row = con.execute(
                """
                SELECT biomedical_code, biomedical_display
                FROM concept_mappings
                WHERE UPPER(biomedical_code) = ? LIMIT 1
                """,
                (clean,),
            ).fetchone()
            if not m_row:
                return None
            return {
                "valid": True,
                "code": m_row[0],
                "title": m_row[1] or m_row[0],
                "release_id": settings.WHO_ICD11_RELEASE_ID,
                "source": "sqlite_offline_fallback",
                "uri": f"{settings.ICD11_BIO_SYSTEM_URI}/{m_row[0]}",
            }
        return {
            "valid": True,
            "code": row[0],
            "title": row[1],
            "definition": row[2],
            "module": row[3],
            "release_id": settings.WHO_ICD11_RELEASE_ID,
            "source": "sqlite_offline_fallback",
            "uri": row[4] or f"{settings.ICD11_TM2_SYSTEM_URI}/{row[0]}",
        }
    finally:
        con.close()


async def _fetch_access_token(client: httpx.AsyncClient) -> Optional[str]:
    now = time.monotonic()
    with _LOCK:
        if _TOKEN_CACHE["access_token"] and now < (_TOKEN_CACHE["expires_at"] - 60.0):
            return _TOKEN_CACHE["access_token"]

    cid = (os.getenv("WHO_ICD11_CLIENT_ID") or settings.WHO_ICD11_CLIENT_ID or "").strip()
    csec = (os.getenv("WHO_ICD11_CLIENT_SECRET") or settings.WHO_ICD11_CLIENT_SECRET or "").strip()
    if not cid or not csec:
        return None

    try:
        resp = await client.post(
            settings.WHO_ICD11_TOKEN_URL,
            data={"grant_type": "client_credentials", "scope": "icdapi_access"},
            auth=(cid, csec),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        resp.raise_for_status()
        payload = resp.json()
        token = payload.get("access_token")
        expires_in = int(payload.get("expires_in", 3600) or 3600)
        if token:
            with _LOCK:
                _TOKEN_CACHE["access_token"] = token
                _TOKEN_CACHE["expires_at"] = time.monotonic() + expires_in
            return token
    except Exception as exc:
        logger.warning("WHO ICD-11 OAuth2 token acquisition failed: %s", type(exc).__name__)
    return None


async def search_who_icd11(query: str, limit: int = 10, language: str = "en") -> Dict[str, Any]:
    """
    Search WHO ICD-11 MMS linearization via official API v2 when credentials are configured,
    with TTL caching, rate limiting, and automatic offline SQLite fallback.
    """
    clean_q = (query or "").strip()
    if not clean_q:
        return {"query": "", "source": "none", "results": [], "release_id": settings.WHO_ICD11_RELEASE_ID}

    cache_key = f"search:{clean_q.lower()}:{limit}:{language}"
    with _LOCK:
        cached = _RESULT_CACHE.get(cache_key)
        if cached and time.monotonic() - cached[0] < _RESULT_TTL_SECONDS:
            return cached[1]

    release_id = (os.getenv("WHO_ICD11_RELEASE_ID") or settings.WHO_ICD11_RELEASE_ID).strip()
    if not is_who_configured() or not _check_rate_limit():
        out = {
            "query": clean_q,
            "source": "sqlite_offline_fallback",
            "release_id": release_id,
            "who_api_live": False,
            "results": _local_fallback_search(clean_q, limit=limit),
        }
        return out

    timeout = httpx.Timeout(connect=3.0, read=settings.WHO_ICD11_TIMEOUT_SECONDS, write=5.0, pool=3.0)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            token = await _fetch_access_token(client)
            if not token:
                return {
                    "query": clean_q,
                    "source": "sqlite_offline_fallback",
                    "release_id": release_id,
                    "who_api_live": False,
                    "results": _local_fallback_search(clean_q, limit=limit),
                }
            url = f"{settings.WHO_ICD11_API_BASE}/release/11/{release_id}/mms/search"
            resp = await client.get(
                url,
                params={"q": clean_q, "useFlexisearch": "true", "flatResults": "true"},
                headers={
                    "Authorization": f"Bearer {token}",
                    "API-Version": "v2",
                    "Accept-Language": language,
                    "Accept": "application/json",
                },
            )
            resp.raise_for_status()
            data = resp.json()
            entities = (data.get("destinationEntities") or [])[:limit]
            formatted = [
                {
                    "code": e.get("theCode") or "",
                    "title": (e.get("title") or "").replace("<em class='found'>", "").replace("</em>", ""),
                    "score": e.get("score"),
                    "uri": e.get("id") or "",
                    "chapter": e.get("chapter") or "",
                    "source": "who_icd11_api_v2",
                }
                for e in entities
            ]
            out = {
                "query": clean_q,
                "source": "who_icd11_api_v2",
                "release_id": release_id,
                "who_api_live": True,
                "results": formatted,
            }
            with _LOCK:
                _RESULT_CACHE[cache_key] = (time.monotonic(), out)
            return out
    except Exception as exc:
        logger.warning("WHO ICD-11 search failed, using SQLite fallback: %s", type(exc).__name__)
        return {
            "query": clean_q,
            "source": "sqlite_offline_fallback",
            "release_id": release_id,
            "who_api_live": False,
            "fallback_reason": type(exc).__name__,
            "results": _local_fallback_search(clean_q, limit=limit),
        }


async def validate_who_icd11_code(code: str, language: str = "en") -> Dict[str, Any]:
    """
    Validate an ICD-11 code against official WHO API v2 (`/mms/codeinfo/{code}`) when configured,
    falling back seamlessly to the local SQLite ICD-11 TM2 / MMS registry.
    """
    clean_code = (code or "").strip()
    if not clean_code:
        return {"valid": False, "code": "", "error": "Code cannot be empty."}

    release_id = (os.getenv("WHO_ICD11_RELEASE_ID") or settings.WHO_ICD11_RELEASE_ID).strip()
    cache_key = f"code:{clean_code.upper()}:{release_id}:{language}"
    with _LOCK:
        cached = _RESULT_CACHE.get(cache_key)
        if cached and time.monotonic() - cached[0] < _RESULT_TTL_SECONDS:
            return cached[1]

    if not is_who_configured() or not _check_rate_limit():
        local = _local_fallback_lookup(clean_code)
        if local:
            return local
        return {
            "valid": False,
            "code": clean_code,
            "release_id": release_id,
            "source": "sqlite_offline_fallback",
            "message": f"Code '{clean_code}' not found in local ICD-11 cache and WHO credentials are not set.",
        }

    timeout = httpx.Timeout(connect=3.0, read=settings.WHO_ICD11_TIMEOUT_SECONDS, write=5.0, pool=3.0)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            token = await _fetch_access_token(client)
            if not token:
                local = _local_fallback_lookup(clean_code)
                return local or {"valid": False, "code": clean_code, "source": "sqlite_offline_fallback"}

            headers = {
                "Authorization": f"Bearer {token}",
                "API-Version": "v2",
                "Accept-Language": language,
                "Accept": "application/json",
            }
            info_url = f"{settings.WHO_ICD11_API_BASE}/release/11/{release_id}/mms/codeinfo/{clean_code}"
            resp = await client.get(info_url, headers=headers)
            if resp.status_code == 404:
                return {"valid": False, "code": clean_code, "release_id": release_id, "source": "who_icd11_api_v2"}
            resp.raise_for_status()
            info_data = resp.json()
            stem_uri = info_data.get("stemId") or ""
            title = clean_code
            definition = ""
            if stem_uri:
                ent_resp = await client.get(stem_uri, headers=headers)
                if ent_resp.status_code == 200:
                    ent = ent_resp.json()
                    title = ((ent.get("title") or {}).get("@value")) or title
                    definition = ((ent.get("definition") or {}).get("@value")) or ""

            out = {
                "valid": True,
                "code": info_data.get("code") or clean_code,
                "title": title,
                "definition": definition,
                "release_id": release_id,
                "uri": stem_uri,
                "source": "who_icd11_api_v2",
            }
            with _LOCK:
                _RESULT_CACHE[cache_key] = (time.monotonic(), out)
            return out
    except Exception as exc:
        logger.warning("WHO ICD-11 codeinfo failed, falling back to SQLite: %s", type(exc).__name__)
        local = _local_fallback_lookup(clean_code)
        return local or {
            "valid": False,
            "code": clean_code,
            "release_id": release_id,
            "source": "sqlite_offline_fallback",
            "fallback_reason": type(exc).__name__,
        }
