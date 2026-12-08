# AYUSHBridge Clinical & Terminology Validation Report

## 1. Dataset Inventory (`data/ayushbridge.db`)
- **NAMASTE Concepts (`ayush_codes`):** **7,358** total codes ingested from official National Morbidity Excel datasets:
  - Ayurveda (`ayurveda`): **2,910** codes
  - Siddha (`siddha`): **1,926** codes
  - Unani (`unani`): **2,522** codes
- **WHO ICD-11 Chapter 26 / TM2 (`icd11_tm_concepts`):** **1,132** concepts (1,120 WHO TM2 catalog concepts + 12 curated reference target entries backfilled to eliminate orphan targets).
- **Concept Mappings (`concept_mappings`):** **1,403** harmonized crosswalks (`missing_tm2_targets: 0`).
- **Verification Queue (`mapping_verifications`):** **54** verification records tracked with immutable transition logs in `mapping_verification_history`.

## 2. Search & Transliteration Capabilities (`backend/services/terminology_engine.py`)
- **Strategies supported:** Exact code lookup (`AAA-1`, `EC-3`, `A-2`, `BD`), SQLite FTS5 BM25 search (`ayush_fts`), ISO-15919/ITRANS phonetic transliteration (`Jwara` <-> `jvaraH`), Unicode diacritic normalization (`Shaqīqa` <-> `Shaqiqa`), native script normalization (Devanagari, Tamil, Arabic/Urdu), and trigram Sorensen-Dice similarity ranking.
- **Safe edge-case behavior:** Empty/whitespace queries and unknown codes return empty/unmatched responses safely without fabricating codes.

## 3. Observed Performance Benchmarks (`scratch/perf_benchmark.py`)
- `AAA-1`: **4.52 ms** (1 hit)
- `Amavata`: **4.144 ms** (5 hits)
- `Shaqiqa`: **3.829 ms** (5 hits)
- `Kalancakappatai`: **4.205 ms** (3 hits)
- `Migraine`: **0.541 ms** (5 hits)
- `वातसञ्चयः` (Devanagari): **1.972 ms** (2 hits)
- Non-existent term: **4.658 ms** (0 hits)

## 4. Known Terminology Governance Limitations
1. **Source Code Formatting Variance:** 678 `concept_mappings.source_code` entries store normalized short codes (e.g., `AAA-1`) while `ayush_codes.code` from the ingested Excel sheets includes composite prefixes such as `SR11 (AAA-1)`. Both are indexed cleanly in memory by `TerminologyEngine`, though direct SQL joins should normalize prefixes.
2. **Clinical Governance:** Automated confidence scores represent lexical/FTS5/semantic similarity only and MUST NOT be treated as clinically approved without human-in-the-loop sign-off (`approved` status by a qualified `terminology_expert`).
