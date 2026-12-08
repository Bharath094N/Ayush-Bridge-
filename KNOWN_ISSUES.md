# AYUSHBridge Known Issues & Remaining Limitations

1. **External Clinical & Regulatory Sign-Off Required:**
   - Automated confidence scores on unreviewed mappings are similarity heuristics only; `mapping_verifications` records in `pending` / `under_review` / `requires_revision` state require qualified domain expert review before clinical reliance.
   - Formal compliance with India's **DPDP Act** and **ABDM Milestone (M1–M3)** certification requires institutional governance, consent workflows, and accredited external assessment.

2. **FHIR R4 India NRCES IG & `bdl-1` Caveat:**
   - `fhir.resources.R4B` validates base HL7 FHIR R4B resource schemas locally, but full evaluation against **NRCES India StructureDefinition profiles** requires running an external HL7 FHIR Java Validator loaded with the `in.nrces.ndhm.fhir.r4` IG package.
   - `GET /api/v1/patients/{id}/fhir-bundle` retains `"total"` on a `"document"` Bundle for backward API compatibility with existing callers/tests (`tests/test_healthcare_platform.py`).

3. **External Credentials Not Provisioned in Local `.env`:**
   - `WHO_ICD11_CLIENT_ID` and `WHO_ICD11_CLIENT_SECRET` are unset by default; WHO ICD-11 endpoints seamlessly fall back to the local SQLite `icd11_tm_concepts` and `concept_mappings` registry until credentials are added.
   - If the configured `MONGO_URI` cluster is unreachable from a restricted network, writes are queued reliably in SQLite `sync_outbox` and synced upon recovery via `reconcile_sqlite_to_mongodb()`.

4. **NAMASTE `ayush_codes.code` Prefix Variance:**
   - 678 rows in `concept_mappings.source_code` use short codes (e.g., `AAA-1`) while `ayush_codes.code` from the National Ayurveda Morbidity Excel sheet stores composite labels (e.g., `SR11 (AAA-1)`). `TerminologyEngine` normalizes and indexes both transparently in memory.

5. **Static Dependency Test Warning:**
   - `fastapi.testclient` emits 1 upstream `StarletteDeprecationWarning` regarding `httpx` when executing `pytest`.
