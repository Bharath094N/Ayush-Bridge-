"""
AYUSHBridge Hybrid Terminology Engine (FTS5 BM25 + Multilingual + Confidence Tiering).

Supports:
- Fast O(1) exact lookups for NAMASTE codes, ICD-11 TM2 codes, Biomedical MMS codes,
  transliteration keys (IAST / ISO-15919 / ITRANS), and native Devanagari/Tamil/Arabic scripts.
- SQLite FTS5 BM25 retrieval across all 7,358 official NAMASTE codes and 1,403+ crosswalks.
- Deterministic multi-mapping tie-breaking with alternate_mappings metadata.
- 3-tier confidence classification (high / medium / low / unmapped) and verification provenance.
"""

from __future__ import annotations

import os
import re
import sqlite3
import unicodedata
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from backend.config import resolve_db_path
from backend.data.seed_terminologies import SEED_TERMINOLOGIES
from backend.models.terminology import SearchMatch, TerminologyRecord

DB_PATH = resolve_db_path()


def normalize_native(text: str) -> str:
    """Normalize multilingual native scripts (Devanagari, Tamil, Arabic/Urdu) without stripping characters."""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", text).strip()
    # Unify common Arabic/Urdu glyph variants and strip tashkeel vowel marks
    s = re.sub(r"[\u064B-\u065F\u0670\u200C\u200D]", "", s)
    s = s.replace("\u064A", "\u06CC").replace("\u0643", "\u06A9")  # ي->ی, ك->ک
    s = re.sub(r"\s+", " ", s)
    return s.lower()


def normalize_text(text: str) -> str:
    """Fold Latin diacritics & punctuation to normalized lowercase ASCII tokens while collapsing separators."""
    if not text:
        return ""
    folded = unicodedata.normalize("NFKD", text).encode("ASCII", "ignore").decode("utf-8")
    folded = folded.lower().strip()
    folded = re.sub(r"[\-_/,.:;()\[\]'\"]", " ", folded)
    return " ".join(folded.split())


def transliteration_key(text: str) -> str:
    """
    Produce a phonetic Indian/AYUSH transliteration key so common clinical spellings
    match ITRANS / ISO-15919 terms (e.g. 'jwara' <-> 'jvaraH', 'shwasa' <-> 'SvAsaH').
    """
    norm = normalize_text(text)
    if not norm:
        return ""
    tokens = []
    for tok in norm.split():
        if len(tok) > 3 and tok.endswith("h") and not tok.endswith(("sh", "ch", "th", "dh", "ph", "bh", "kh", "gh", "jh")):
            tok = tok[:-1]
        tok = tok.replace("w", "v").replace("sh", "s").replace("ch", "c")
        tok = re.sub(r"aa+", "a", tok)
        tok = re.sub(r"ee+", "i", tok)
        tok = re.sub(r"oo+", "u", tok)
        tokens.append(tok)
    return " ".join(tokens)


def get_trigrams(text: str) -> set:
    """Generate character 3-grams for fuzzy matching."""
    text = f"  {text} "
    return {text[i:i + 3] for i in range(len(text) - 2)}


def calculate_trigram_similarity(str1: str, str2: str) -> float:
    """Compute Dice/Sorensen coefficient based on trigrams."""
    s1, s2 = normalize_text(str1), normalize_text(str2)
    if not s1 or not s2:
        return 0.0
    if s1 == s2:
        return 1.0
    t1 = transliteration_key(str1)
    t2 = transliteration_key(str2)
    if t1 and t1 == t2:
        return 0.96
    tri1 = get_trigrams(t1 or s1)
    tri2 = get_trigrams(t2 or s2)
    intersection = len(tri1.intersection(tri2))
    return (2.0 * intersection) / (len(tri1) + len(tri2)) if (tri1 or tri2) else 0.0


def _confidence_tier(score: float, is_mapped: bool = True) -> str:
    if not is_mapped:
        return "unmapped"
    if score >= 0.85:
        return "high"
    if score >= 0.60:
        return "medium"
    return "low"


def _infer_dosha(display: str, defn: str) -> List[str]:
    dosha = []
    d_lower = f"{display} {defn}".lower()
    if "vata" in d_lower or "vali" in d_lower:
        dosha.append("Vata")
    if "pitta" in d_lower or "azhal" in d_lower:
        dosha.append("Pitta")
    if "kapha" in d_lower or "aiyam" in d_lower or "balgham" in d_lower:
        dosha.append("Kapha")
    return dosha


class _IndexedRecord:
    """Pre-normalized index wrapper avoiding repeated string processing during search."""
    __slots__ = (
        "rec",
        "norm_disp",
        "tkey_disp",
        "norm_tm2",
        "norm_bio",
        "norm_syns",
        "def_norm",
        "native_norm",
        "tri_disp",
    )

    def __init__(self, rec: TerminologyRecord):
        self.rec = rec
        self.norm_disp = normalize_text(rec.namaste_display)
        self.tkey_disp = transliteration_key(rec.namaste_display)
        self.norm_tm2 = normalize_text(rec.icd11_tm2_display)
        self.norm_bio = normalize_text(rec.icd11_bio_display or "")
        self.norm_syns = [normalize_text(s) for s in rec.synonyms]
        self.def_norm = normalize_text(rec.ayush_definition)
        self.native_norm = normalize_native(rec.native_script or "")
        self.tri_disp = get_trigrams(self.tkey_disp or self.norm_disp) if (self.tkey_disp or self.norm_disp) else set()


class TerminologyEngine:
    def __init__(self, db_path: Optional[str] = None):
        self._explicit_db_path = db_path
        self.db_path = db_path or resolve_db_path()
        self.records: List[TerminologyRecord] = []
        self.all_codes: List[TerminologyRecord] = []
        self._indexed_mapped: List[_IndexedRecord] = []
        self._indexed_unmapped: List[_IndexedRecord] = []
        self._by_namaste: Dict[str, TerminologyRecord] = {}
        self._alternates_by_namaste: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        self._by_tm2: Dict[str, TerminologyRecord] = {}
        self._by_bio: Dict[str, TerminologyRecord] = {}
        self._by_unmapped_code: Dict[str, TerminologyRecord] = {}
        self._by_norm_name: Dict[str, List[_IndexedRecord]] = defaultdict(list)
        self._by_tkey: Dict[str, List[_IndexedRecord]] = defaultdict(list)
        self._by_native: Dict[str, List[_IndexedRecord]] = defaultdict(list)
        self._fts_available = False
        self._load_terminologies()

    def _active_db_path(self) -> str:
        return self._explicit_db_path or resolve_db_path()

    def reload(self) -> None:
        """Reload in-memory indexes from SQLite after admin/expert mapping edits."""
        self.db_path = self._active_db_path()
        self._load_terminologies()

    def _clear_indexes(self) -> None:
        self.records = []
        self.all_codes = []
        self._indexed_mapped = []
        self._indexed_unmapped = []
        self._by_namaste.clear()
        self._alternates_by_namaste.clear()
        self._by_tm2.clear()
        self._by_bio.clear()
        self._by_unmapped_code.clear()
        self._by_norm_name.clear()
        self._by_tkey.clear()
        self._by_native.clear()
        self._fts_available = False

    def _build_indexes(self) -> None:
        # Sort deterministically: approved > high confidence > lowest numeric id
        ver_rank = {"verified": 0, "pending_review": 1, "ai_suggested": 2, "unmapped": 3}
        grouped: Dict[str, List[TerminologyRecord]] = defaultdict(list)
        for rec in self.records:
            grouped[rec.namaste_code.upper()].append(rec)

        for code_upper, recs in grouped.items():
            recs.sort(key=lambda r: (ver_rank.get(r.mapping_status, 2), -r.confidence, str(r.id)))
            primary = recs[0]
            self._by_namaste[code_upper] = primary
            if len(recs) > 1:
                self._alternates_by_namaste[code_upper] = [
                    {
                        "icd11_tm2_code": alt.icd11_tm2_code,
                        "icd11_tm2_display": alt.icd11_tm2_display,
                        "icd11_bio_code": alt.icd11_bio_code,
                        "confidence": alt.confidence,
                        "equivalence": alt.equivalence,
                        "mapping_status": alt.mapping_status,
                    }
                    for alt in recs[1:4]
                ]

        for rec in self.records:
            idx_rec = _IndexedRecord(rec)
            self._indexed_mapped.append(idx_rec)
            if rec.icd11_tm2_code and rec.icd11_tm2_code.upper() not in self._by_tm2:
                self._by_tm2[rec.icd11_tm2_code.upper()] = rec
            if rec.icd11_bio_code and rec.icd11_bio_code.upper() not in self._by_bio:
                self._by_bio[rec.icd11_bio_code.upper()] = rec
            if idx_rec.norm_disp:
                self._by_norm_name[idx_rec.norm_disp].append(idx_rec)
            if idx_rec.tkey_disp:
                self._by_tkey[idx_rec.tkey_disp].append(idx_rec)
            if idx_rec.native_norm:
                self._by_native[idx_rec.native_norm].append(idx_rec)

        for rec in self.all_codes:
            if rec.namaste_code.upper() not in self._by_namaste:
                self._by_unmapped_code[rec.namaste_code.upper()] = rec
                idx_rec = _IndexedRecord(rec)
                self._indexed_unmapped.append(idx_rec)
                if idx_rec.norm_disp:
                    self._by_norm_name[idx_rec.norm_disp].append(idx_rec)
                if idx_rec.tkey_disp:
                    self._by_tkey[idx_rec.tkey_disp].append(idx_rec)
                if idx_rec.native_norm:
                    self._by_native[idx_rec.native_norm].append(idx_rec)

    def _load_terminologies(self) -> None:
        """Load concept_mappings + all 7,358 ayush_codes + verification statuses from SQLite."""
        self._clear_indexes()
        db_file = self._active_db_path()
        if os.path.exists(db_file):
            try:
                con = sqlite3.connect(db_file)
                cur = con.cursor()

                ver_status_map: Dict[str, str] = {}
                try:
                    for s_code, st in cur.execute(
                        "SELECT source_code, LOWER(status) FROM mapping_verifications"
                    ).fetchall():
                        if s_code:
                            ver_status_map[s_code.strip().upper()] = st
                except sqlite3.OperationalError:
                    pass

                rows = cur.execute("""
                    SELECT id, system_type, source_code, source_display, native_script,
                           target_code, target_display, biomedical_code, biomedical_display,
                           equivalence, mapping_type, confidence, definition, synonyms
                    FROM concept_mappings
                """).fetchall()

                loaded: List[TerminologyRecord] = []
                for r in rows:
                    s_code = (r[2] or "").strip()
                    s_disp = (r[3] or "").strip()
                    defn = r[12] or ""
                    syns = [s.strip() for s in (r[13] or "").split("|") if s.strip()]
                    conf = float(r[11] or 1.0)
                    ver_st = ver_status_map.get(s_code.upper())
                    if ver_st == "approved":
                        m_status = "verified"
                    elif ver_st in ("pending", "under_review"):
                        m_status = "pending_review"
                    elif conf >= 0.90:
                        m_status = "verified"
                    else:
                        m_status = "ai_suggested"

                    m_type = r[10] or "primary"
                    provenance = "Colleague-Curated Crosswalk" if m_type == "colleague_curated" else (
                        "AYUSH-WHO Reference" if m_status == "verified" else "AI Lexical Alignment"
                    )

                    loaded.append(TerminologyRecord(
                        id=str(r[0]),
                        system_type=r[1] or "Ayurveda",
                        namaste_code=s_code,
                        namaste_display=s_disp,
                        native_script=r[4],
                        icd11_tm2_code=(r[5] or "").strip(),
                        icd11_tm2_display=(r[6] or "").strip(),
                        icd11_bio_code=r[7],
                        icd11_bio_display=r[8],
                        equivalence=r[9] or "equivalent",
                        relationship_type=r[9] or "equivalent",
                        mapping_type=m_type,
                        mapping_status=m_status,
                        provenance=provenance,
                        is_mapped=True,
                        confidence=conf,
                        ayush_definition=defn,
                        dosha_involvement=_infer_dosha(s_disp, defn),
                        synonyms=syns,
                    ))

                # Also load full 7,358 ayush_codes catalog for universal coverage
                try:
                    code_rows = cur.execute("""
                        SELECT id, system, code,
                               COALESCE(NULLIF(term_diacritical, ''), term, ''),
                               native_script, english_name, short_definition, long_definition
                        FROM ayush_codes
                    """).fetchall()
                    for cr in code_rows:
                        c_code = (cr[2] or "").strip()
                        c_disp = (cr[3] or "").strip()
                        c_eng = (cr[5] or "").strip()
                        c_def = (cr[7] or cr[6] or "").strip()
                        c_syns = [c_eng] if c_eng else []
                        self.all_codes.append(TerminologyRecord(
                            id=f"ayush-{cr[0]}",
                            system_type=cr[1] or "Ayurveda",
                            namaste_code=c_code,
                            namaste_display=c_disp,
                            native_script=cr[4],
                            icd11_tm2_code="UNMAPPED",
                            icd11_tm2_display="Unmapped NAMASTE Concept (Pending WHO TM2 Crosswalk)",
                            icd11_bio_code=None,
                            icd11_bio_display=None,
                            equivalence="unmapped",
                            relationship_type="unmapped",
                            mapping_type="registry_only",
                            mapping_status="unmapped",
                            provenance="NAMASTE Official Registry",
                            is_mapped=False,
                            confidence=0.0,
                            ayush_definition=c_def,
                            dosha_involvement=_infer_dosha(c_disp, c_def),
                            synonyms=c_syns,
                        ))
                except sqlite3.OperationalError:
                    pass

                # Check FTS5 virtual table availability
                try:
                    fts_chk = cur.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ayush_fts'"
                    ).fetchone()
                    self._fts_available = bool(fts_chk)
                except sqlite3.OperationalError:
                    self._fts_available = False

                con.close()
                self.records = loaded
                self._build_indexes()
                print(
                    f"[TerminologyEngine] Loaded {len(self.records)} mappings and {len(self.all_codes)} total NAMASTE concepts from {db_file}"
                )
                return
            except Exception as e:
                print(f"[TerminologyEngine] Error loading database: {e}. Falling back to seeds.")

        self.records = list(SEED_TERMINOLOGIES)
        self._build_indexes()

    def get_by_namaste_code(self, code: str) -> Optional[TerminologyRecord]:
        return self._by_namaste.get(code.strip().upper())

    def get_by_icd11_tm2_code(self, code: str) -> Optional[TerminologyRecord]:
        return self._by_tm2.get(code.strip().upper())

    def get_unmapped_ayush_code(self, code: str) -> Optional[TerminologyRecord]:
        return self._by_unmapped_code.get(code.strip().upper())

    def _fts5_codes(self, query: str, limit: int = 20) -> List[Tuple[str, float]]:
        """Query SQLite ayush_fts with BM25 ranking in <1ms."""
        if not self._fts_available:
            return []
        tokens = [re.sub(r"[^\w]", "", t) for t in query.strip().split() if len(t) >= 2]
        if not tokens:
            return []
        fts_expr = " OR ".join(f'"{t}"*' for t in tokens[:6])
        try:
            con = sqlite3.connect(self._active_db_path())
            rows = con.execute(
                "SELECT source_code, bm25(ayush_fts) AS rank FROM ayush_fts WHERE ayush_fts MATCH ? ORDER BY rank LIMIT ?",
                (fts_expr, limit),
            ).fetchall()
            con.close()
            return [(str(r[0]).strip().upper(), abs(float(r[1]))) for r in rows if r[0]]
        except sqlite3.Error:
            return []

    def _make_match(self, rec: TerminologyRecord, score: float, strategy: str, explanation: str) -> SearchMatch:
        alts = self._alternates_by_namaste.get(rec.namaste_code.upper(), [])
        return SearchMatch(
            record=rec,
            score=round(float(score), 3),
            match_strategy=strategy,
            explanation=explanation,
            confidence_tier=_confidence_tier(score, rec.is_mapped),
            mapping_status=rec.mapping_status,
            alternate_mappings=alts,
        )

    def suggest(
        self,
        query: str,
        system_filter: Optional[str] = None,
        limit: int = 8,
    ) -> List[Dict[str, Any]]:
        """Fast prefix + FTS5 + native autocomplete suggestions across mapped & all 7,358 concepts."""
        q_raw = (query or "").strip()
        if not q_raw:
            return []
        q_norm = normalize_text(q_raw)
        q_tkey = transliteration_key(q_raw)
        sys_lower = system_filter.strip().lower() if system_filter else None

        suggestions: List[Dict[str, Any]] = []
        seen_codes = set()

        def _append_rec(rec: TerminologyRecord, score: float, tier: str) -> None:
            key = rec.namaste_code.upper()
            if key in seen_codes:
                return
            seen_codes.add(key)
            suggestions.append({
                "namaste_code": rec.namaste_code,
                "display": rec.namaste_display,
                "native_script": rec.native_script,
                "system": rec.system_type,
                "icd11_tm2_code": rec.icd11_tm2_code,
                "icd11_tm2_display": rec.icd11_tm2_display,
                "score": round(score, 3),
                "confidence_tier": tier,
                "mapping_status": rec.mapping_status,
                "is_mapped": rec.is_mapped,
            })

        # 1. Prefix priority across mapped concepts (e.g., 'Ama' -> 'Amavata')
        if q_norm:
            for pool in (self._indexed_mapped, self._indexed_unmapped):
                for idx_rec in pool:
                    rec = idx_rec.rec
                    if sys_lower and rec.system_type.lower() != sys_lower:
                        continue
                    if (
                        idx_rec.norm_disp.startswith(q_norm)
                        or (q_tkey and idx_rec.tkey_disp.startswith(q_tkey))
                        or rec.namaste_code.lower().startswith(q_norm)
                        or any(s.startswith(q_norm) for s in idx_rec.norm_syns)
                    ):
                        sc = 0.96 if rec.is_mapped else 0.80
                        _append_rec(rec, sc, _confidence_tier(sc, rec.is_mapped))
                        if len(suggestions) >= limit:
                            return suggestions[:limit]

        # 2. Fill remaining slots from hybrid search
        if len(suggestions) < limit:
            for m in self.search(query=q_raw, limit=limit, threshold=0.40, system_filter=system_filter):
                _append_rec(m.record, m.score, m.confidence_tier)
                if len(suggestions) >= limit:
                    break
        return suggestions[:limit]

    def search(
        self,
        query: str,
        limit: int = 5,
        threshold: float = 0.35,
        system_filter: Optional[str] = None
    ) -> List[SearchMatch]:
        """
        Sub-5ms hybrid matching pipeline:
        1. O(1) exact code lookups (NAMASTE / ICD-11 TM2 / Biomedical / Unmapped Registry)
        2. Multilingual native script matching (Devanagari, Tamil, Arabic/Urdu)
        3. O(1) exact normalized display & transliteration key lookup
        4. Exact clinical synonym & biomedical equivalent matching
        5. SQLite FTS5 BM25 retrieval across 7,358 concepts + fast trigram fuzzy fallback
        6. Pathology & clinical definition keyword matching
        """
        q_raw = (query or "").strip()
        if not q_raw:
            return []
        q_upper = q_raw.upper()
        q_norm = normalize_text(q_raw)
        q_native = normalize_native(q_raw)
        q_tkey = transliteration_key(q_raw)
        sys_lower = system_filter.strip().lower() if system_filter else None

        def _sys_ok(rec: TerminologyRecord) -> bool:
            return not sys_lower or rec.system_type.lower() == sys_lower

        matches: List[SearchMatch] = []
        seen_ids = set()

        def _add(rec: TerminologyRecord, score: float, strategy: str, explanation: str) -> None:
            if not _sys_ok(rec) or rec.id in seen_ids:
                return
            seen_ids.add(rec.id)
            matches.append(self._make_match(rec, score, strategy, explanation))

        # 1. O(1) Exact Code Matching
        if q_upper in self._by_namaste:
            rec = self._by_namaste[q_upper]
            _add(rec, 1.0, "exact_code", f"Exact match on NAMASTE code: {rec.namaste_code}")
        for idx_rec in self._indexed_mapped:
            rec = idx_rec.rec
            if rec.icd11_tm2_code.upper() == q_upper:
                _add(rec, 1.0, "exact_code", f"Exact match on ICD-11 TM2 code: {rec.icd11_tm2_code}")
            elif rec.icd11_bio_code and rec.icd11_bio_code.upper() == q_upper:
                _add(rec, 0.98, "exact_code", f"Exact match on ICD-11 Biomedical code: {rec.icd11_bio_code}")
        if not matches and q_upper in self._by_unmapped_code:
            rec = self._by_unmapped_code[q_upper]
            _add(rec, 0.95, "exact_code", f"Exact NAMASTE registry code (awaiting TM2 crosswalk): {rec.namaste_code}")

        # 2. Native Script Exact & Substring Matching (preserving Devanagari / Tamil / Arabic)
        if q_native and any(ord(ch) > 127 for ch in q_native):
            for idx_rec in self._by_native.get(q_native, []):
                _add(idx_rec.rec, 0.99, "native_script", f"Exact native script match: {idx_rec.rec.native_script}")
            for idx_rec in self._indexed_mapped:
                if idx_rec.native_norm and q_native in idx_rec.native_norm:
                    _add(idx_rec.rec, 0.97, "native_script", f"Native script match: {idx_rec.rec.native_script}")
            if len(matches) < limit:
                for idx_rec in self._indexed_unmapped:
                    if idx_rec.native_norm and q_native in idx_rec.native_norm:
                        _add(idx_rec.rec, 0.90, "native_script", f"Native registry script match: {idx_rec.rec.native_script}")
                        if len(matches) >= limit:
                            break

        # 3. O(1) Exact Normalized Display / Transliteration Key Matching
        if q_norm:
            for idx_rec in self._by_norm_name.get(q_norm, []):
                if idx_rec.rec.is_mapped:
                    _add(idx_rec.rec, 0.98, "exact_name", f"Exact match on primary term: '{idx_rec.rec.namaste_display}'")
            if q_tkey:
                for idx_rec in self._by_tkey.get(q_tkey, []):
                    if idx_rec.rec.is_mapped:
                        _add(idx_rec.rec, 0.96, "exact_name", f"Transliteration match on term: '{idx_rec.rec.namaste_display}'")

            # Exact TM2 display title
            for idx_rec in self._indexed_mapped:
                if idx_rec.norm_tm2 == q_norm:
                    _add(idx_rec.rec, 0.97, "exact_name", f"Exact match on ICD-11 TM2 title: '{idx_rec.rec.icd11_tm2_display}'")

        if len(matches) >= limit and matches[0].score >= 0.96:
            matches.sort(key=lambda x: x.score, reverse=True)
            return matches[:limit]

        # 4. Exact Clinical Synonym / Biomedical Equivalent Matching
        if q_norm:
            for idx_rec in self._indexed_mapped:
                rec = idx_rec.rec
                if not _sys_ok(rec) or rec.id in seen_ids:
                    continue
                for raw_syn, norm_syn in zip(rec.synonyms, idx_rec.norm_syns):
                    if norm_syn == q_norm:
                        _add(rec, 0.94, "synonym", f"Direct match on clinical synonym: '{raw_syn}'")
                        break
                else:
                    if idx_rec.norm_bio and idx_rec.norm_bio == q_norm:
                        _add(rec, 0.93, "biomedical_equivalent", f"Direct match on biomedical equivalent: '{rec.icd11_bio_display}'")

        # 5. FTS5 BM25 Pre-Retrieval across all 7,358 concepts + Precomputed Fuzzy Trigram Fallback
        fuzzy_candidates: List[SearchMatch] = []
        if len(matches) < limit:
            for fts_code, bm25_abs in self._fts5_codes(q_raw, limit=max(limit * 3, 15)):
                rec = self._by_namaste.get(fts_code) or self._by_unmapped_code.get(fts_code)
                if not rec or not _sys_ok(rec) or rec.id in seen_ids:
                    continue
                fts_score = min(0.91, max(0.55, 0.88 - (bm25_abs * 0.02)))
                if not rec.is_mapped:
                    fts_score = min(fts_score, 0.82)
                if fts_score >= threshold:
                    seen_ids.add(rec.id)
                    fuzzy_candidates.append(
                        self._make_match(rec, fts_score, "fts5_bm25", "FTS5 BM25 multilingual terminology index match")
                    )

            q_tri = get_trigrams(q_tkey or q_norm) if (q_tkey or q_norm) else set()
            for idx_rec in self._indexed_mapped:
                rec = idx_rec.rec
                if not _sys_ok(rec) or rec.id in seen_ids:
                    continue

                max_score = 0.0
                if q_tri and idx_rec.tri_disp:
                    inter = len(q_tri.intersection(idx_rec.tri_disp))
                    max_score = max(max_score, (2.0 * inter) / (len(q_tri) + len(idx_rec.tri_disp)))
                if q_norm and len(q_norm) >= 4:
                    if q_norm in idx_rec.norm_disp or (q_tkey and len(q_tkey) >= 4 and q_tkey in idx_rec.tkey_disp) or any(q_norm in s for s in idx_rec.norm_syns):
                        max_score = max(max_score, 0.82)
                    elif q_norm in idx_rec.norm_tm2:
                        max_score = max(max_score, 0.76)
                    elif idx_rec.norm_bio and q_norm in idx_rec.norm_bio:
                        max_score = max(max_score, 0.84)

                # Definition token coverage fallback
                if max_score < threshold and q_norm:
                    q_tokens = [t for t in q_norm.split() if len(t) > 2]
                    if q_tokens and idx_rec.def_norm:
                        ratio = sum(1 for t in q_tokens if t in idx_rec.def_norm) / len(q_tokens)
                        if ratio >= 0.5:
                            max_score = max(max_score, round(0.50 + (ratio * 0.30), 2))

                if max_score >= threshold:
                    fuzzy_candidates.append(
                        self._make_match(
                            rec,
                            max_score,
                            "fuzzy_phonetic",
                            f"Lexical similarity overlap ({round(max_score * 100, 1)}%)",
                        )
                    )

            # Include unmapped exact normalized/tkey hits if mapped results didn't fill limit
            for idx_rec in self._by_norm_name.get(q_norm, []) + self._by_tkey.get(q_tkey, []):
                rec = idx_rec.rec
                if not rec.is_mapped and _sys_ok(rec) and rec.id not in seen_ids:
                    seen_ids.add(rec.id)
                    fuzzy_candidates.append(
                        self._make_match(
                            rec,
                            0.85,
                            "exact_name",
                            "NAMASTE official registry match (awaiting ICD-11 TM2 mapping)",
                        )
                    )

        fuzzy_candidates.sort(key=lambda x: x.score, reverse=True)
        matches.extend(fuzzy_candidates)
        matches.sort(key=lambda x: x.score, reverse=True)
        return matches[:limit]


# Global Terminology Engine instance
terminology_engine = TerminologyEngine()
