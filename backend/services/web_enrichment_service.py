"""
Supplemental Internet Reference Enrichment Service for AYUSHBridge Local SLM.

Fetches concise, authoritative educational & research summaries from public
zero-key APIs (Wikipedia REST/Search API & Europe PMC biomedical API) to enrich
database-grounded AYUSHBridge responses without ever sending patient PII online.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import unicodedata
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx

from backend.config import settings

logger = logging.getLogger(__name__)

_CACHE_LOCK = threading.Lock()
_WEB_CACHE: Dict[str, Tuple[float, List[Dict[str, str]]]] = {}
_CACHE_TTL_SECONDS = 900.0
_WEB_COOLDOWN_UNTIL = 0.0
_WEB_COOLDOWN_SECONDS = 25.0

_ABHA_RE = re.compile(r"\b\d{2}[-\s]?\d{4}[-\s]?\d{4}[-\s]?\d{4}\b")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+91[-\s]?)?[6-9]\d{9}(?!\d)")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

_QUERY_STOPWORDS = {
    "what", "which", "where", "when", "why", "how", "who", "explain", "tell", "me",
    "about", "define", "meaning", "code", "codes", "tm2", "namaste", "ayushbridge",
    "mapped", "mapping", "mappings", "dual", "coding", "coded", "crosswalk", "find",
    "show", "give", "help", "please", "patient", "uploaded", "document", "pdf", "image",
    "file", "report", "read", "analyze", "summary", "summarize", "previous", "saved",
    "with", "from", "that", "this", "have", "does", "system", "ayush", "fhir", "r4",
}

_STANDARDS_TOPIC_QUERIES = {
    "fhir": "Fast Healthcare Interoperability Resources",
    "hl7": "Fast Healthcare Interoperability Resources",
    "icd-11": "ICD-11",
    "icd 11": "ICD-11",
    "tm2": "Traditional medicine",
    "abdm": "Ayushman Bharat Digital Mission",
    "nrces": "Ayushman Bharat Digital Mission",
    "ayurveda": "Ayurveda",
    "siddha": "Siddha medicine",
    "unani": "Unani medicine",
    "namaste": "Ayurveda",
}

USER_AGENT = "AYUSHBridge-LocalSLM/2.0 (Healthcare Terminology Research)"


def reset_web_enrichment_cache() -> None:
    """Clear in-memory web cache and offline cooldown (used in tests/diagnostics)."""
    global _WEB_COOLDOWN_UNTIL
    with _CACHE_LOCK:
        _WEB_CACHE.clear()
        _WEB_COOLDOWN_UNTIL = 0.0


def _scrub_pii(text: str) -> str:
    if not text:
        return ""
    cleaned = _ABHA_RE.sub("", text)
    cleaned = _PHONE_RE.sub("", cleaned)
    cleaned = _EMAIL_RE.sub("", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def build_safe_web_search_terms(
    question: str,
    retrieved_concepts: Optional[List[Dict[str, Any]]] = None,
) -> List[str]:
    """Build sanitized, PII-free clinical/terminology search phrases for internet lookup."""
    terms: List[str] = []
    q_clean = _scrub_pii(question)
    q_lower = q_clean.lower()

    # 1. Prefer clear biomedical display or clean query disease terms first
    for c in (retrieved_concepts or [])[:2]:
        bio = str(c.get("biomedical") or "").strip()
        if bio and bio != "None":
            m = re.search(r"\(([^)]+)\)", bio)
            bio_name = m.group(1).strip() if m else re.sub(r"^[A-Z0-9.\-]+\s*", "", bio).strip()
            if bio_name and len(bio_name) >= 3 and bio_name not in terms:
                terms.append(bio_name)
        tm2_disp = str(c.get("tm2_display") or "").replace("(TM2)", "").replace("(TM1)", "").strip()
        tm2_disp = re.sub(r"\b(?:pattern|disorder)\b", "", tm2_disp, flags=re.IGNORECASE).strip()
        if tm2_disp and len(tm2_disp) >= 4 and "No direct" not in tm2_disp and tm2_disp not in terms:
            terms.append(tm2_disp)
        disp = str(c.get("namaste_display") or "").strip()
        # Normalize Unicode diacritics (e.g. Shaqīqa -> Shaqiqa) cleanly
        ascii_disp = unicodedata.normalize("NFKD", disp).encode("ascii", "ignore").decode("ascii")
        ascii_disp = re.sub(r"[^A-Za-z\s\-]", " ", ascii_disp).strip()
        if ascii_disp and "~" not in disp and len(ascii_disp) >= 4 and ascii_disp not in terms:
            terms.append(ascii_disp)

    # 2. Standards / AYUSH system terms when matched in question
    for key, mapped_topic in _STANDARDS_TOPIC_QUERIES.items():
        if key in q_lower and mapped_topic not in terms:
            terms.append(mapped_topic)

    # 3. Fallback: extract clean clinical keywords directly from the sanitized question
    if not terms:
        words = [
            w for w in re.findall(r"[A-Za-z][A-Za-z\-]{2,}", q_clean)
            if w.lower() not in _QUERY_STOPWORDS
        ]
        if words:
            terms.append(" ".join(words[:3]))

    return terms[:2]


async def _fetch_wikipedia_summary(client: httpx.AsyncClient, term: str) -> Optional[Dict[str, str]]:
    """Query Wikipedia MediaWiki search + REST summary API."""
    search_url = "https://en.wikipedia.org/w/api.php"
    params = {
        "action": "query",
        "list": "search",
        "srsearch": term,
        "srlimit": 2,
        "format": "json",
    }
    sr = await client.get(search_url, params=params)
    if sr.status_code != 200:
        return None
    hits = ((sr.json().get("query") or {}).get("search") or [])
    if not hits:
        return None

    title = hits[0].get("title") or ""
    if not title:
        return None

    summary_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(title.replace(' ', '_'))}"
    sum_resp = await client.get(summary_url)
    if sum_resp.status_code == 200:
        data = sum_resp.json()
        extract = (data.get("extract") or "").strip()
        page_url = ((data.get("content_urls") or {}).get("desktop") or {}).get("page") or (
            f"https://en.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"
        )
        if extract:
            return {
                "title": data.get("title") or title,
                "source": "Wikipedia Medical/Reference",
                "summary": extract[:460] + ("..." if len(extract) > 460 else ""),
                "url": page_url,
            }
    return None


async def _fetch_europepmc_reference(client: httpx.AsyncClient, term: str) -> Optional[Dict[str, str]]:
    """Query Europe PMC (open biomedical & traditional medicine literature metadata)."""
    url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
    params = {
        "query": f"{term} AND (medicine OR clinical OR ayurveda OR disorder OR therapy)",
        "format": "json",
        "resultType": "lite",
        "pageSize": 1,
    }
    resp = await client.get(url, params=params)
    if resp.status_code != 200:
        return None
    results = ((resp.json().get("resultList") or {}).get("result") or [])
    if not results:
        return None
    art = results[0]
    title = (art.get("title") or "").strip()
    pmid = art.get("pmid")
    pmcid = art.get("pmcid")
    journal = art.get("journalTitle") or "Europe PMC"
    year = art.get("pubYear") or ""
    authors = art.get("authorString") or ""
    if not title:
        return None
    if pmcid:
        art_url = f"https://europepmc.org/article/PMC/{pmcid}"
    elif pmid:
        art_url = f"https://europepmc.org/article/MED/{pmid}"
    else:
        art_url = f"https://europepmc.org/search?query={quote(term)}"

    snippet_parts = [p for p in [journal, str(year) if year else "", authors[:90]] if p]
    return {
        "title": title,
        "source": "Europe PMC Literature",
        "summary": f"Published in {' | '.join(snippet_parts)}." if snippet_parts else "Peer-reviewed biomedical literature record.",
        "url": art_url,
    }


async def fetch_web_enrichment(
    question: str,
    retrieved_concepts: Optional[List[Dict[str, Any]]] = None,
    enabled: bool = True,
) -> List[Dict[str, str]]:
    """
    Fetch supplemental educational/clinical context from public internet APIs.
    Returns `[]` immediately when disabled, in offline cooldown, or when no safe term applies.
    """
    global _WEB_COOLDOWN_UNTIL
    if not enabled or not settings.WEB_ENRICHMENT_ENABLED:
        return []

    is_native_httpx = getattr(httpx.AsyncClient, "__module__", "").startswith("httpx")
    if is_native_httpx and time.monotonic() < _WEB_COOLDOWN_UNTIL:
        return []

    terms = build_safe_web_search_terms(question, retrieved_concepts)
    if not terms:
        return []

    cache_key = "|".join(t.lower() for t in terms)
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _WEB_CACHE.get(cache_key)
        if cached and now - cached[0] < _CACHE_TTL_SECONDS:
            return cached[1]

    timeout = httpx.Timeout(
        connect=min(2.0, settings.WEB_ENRICHMENT_TIMEOUT_SECONDS),
        read=settings.WEB_ENRICHMENT_TIMEOUT_SECONDS,
        write=3.0,
        pool=3.0,
    )
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    collected: List[Dict[str, str]] = []
    seen_urls = set()

    try:
        async with httpx.AsyncClient(timeout=timeout, headers=headers, follow_redirects=True) as client:
            primary_term = terms[0]
            try:
                wiki_item = await _fetch_wikipedia_summary(client, primary_term)
                if wiki_item and wiki_item["url"] not in seen_urls:
                    seen_urls.add(wiki_item["url"])
                    collected.append(wiki_item)
            except (httpx.ConnectError, httpx.TimeoutException) as exc:
                if is_native_httpx:
                    _WEB_COOLDOWN_UNTIL = time.monotonic() + _WEB_COOLDOWN_SECONDS
                logger.info("Web enrichment (Wikipedia) unreachable/timed out: %s", exc)
                return []
            except Exception as exc:
                logger.debug("Wikipedia enrichment skipped: %s", exc)

            try:
                epmc_term = terms[1] if len(terms) > 1 else primary_term
                epmc_item = await _fetch_europepmc_reference(client, epmc_term)
                if epmc_item and epmc_item["url"] not in seen_urls:
                    seen_urls.add(epmc_item["url"])
                    collected.append(epmc_item)
            except (httpx.ConnectError, httpx.TimeoutException):
                pass
            except Exception as exc:
                logger.debug("Europe PMC enrichment skipped: %s", exc)
    except Exception as exc:
        logger.debug("Web enrichment client failed: %s", exc)
        return []

    with _CACHE_LOCK:
        _WEB_CACHE[cache_key] = (time.monotonic(), collected)
    return collected
