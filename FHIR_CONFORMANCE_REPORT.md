# AYUSHBridge HL7 FHIR R4 Conformance Report

## 1. Validation Tooling Used
- **Independent Structural Validator:** `fhir.resources.R4B` (`v8.4.0`, `fhir-core==1.1.13`) — validates HL7 FHIR resource types, required elements, cardinalities, primitive formats, and structural schemas.
- **Custom ABDM / Dual-Coding Validator (`backend/services/dual_coding_service.py`):** Verifies `meta.profile` (`https://nrces.in/ndhm/fhir/r4/StructureDefinition/Condition`), `Patient/<id>` references, `clinicalStatus`, `verificationStatus`, and parallel NAMASTE + ICD-11 TM2 + Biomedical MMS `Coding` entries.

## 2. Resource Conformance Status

| Resource Type | Endpoint / Generator | `fhir.resources.R4B` Result | Notes & Fixes Applied |
| :--- | :--- | :--- | :--- |
| `Condition` | `POST /api/v1/condition/dual-code`, `/batch` | **Valid** | Includes `meta.profile`, `clinicalStatus`, `verificationStatus`, `category`, `code.coding`, `subject`, `recordedDate` |
| `Parameters` | `GET` / `POST /ConceptMap/$translate` | **Valid** | Normalized `equivalence` codes (`related` -> `relatedto`, `broader` -> `wider`, `unmapped` -> `unmatched`) |
| `ConceptMap` | `GET /ConceptMap/namaste-to-icd11tm2` | **Valid** | Exports all 1,403 mappings with FHIR R4-normalized `concept-map-equivalence` values |
| `Patient` | Embedded in `/patients/{id}/fhir-bundle` | **Valid** | Omitted empty `telecom`/`address` arrays (`[]`) when optional patient fields are unset |
| `Composition` | Embedded as `entry[0]` in `/fhir-bundle` | **Valid** | Added required `Composition` header resource (`LOINC 34133-9`) for `Bundle.type = "document"` |
| `Bundle` | `GET /api/v1/patients/{id}/fhir-bundle` | **Valid (with caveat)** | Passes `R4B.Bundle.model_validate` when `total` is omitted; `total` key is retained in API output for backward compatibility with existing API consumers/tests (`bdl-1` invariant note below) |

## 3. Unsupported Profiles & Remaining Limitations
1. **`Bundle.total` on `type="document"` (`bdl-1`):** HL7 FHIR R4 invariant `bdl-1` specifies `total` should only appear on `searchset` or `history` bundles. Retained in JSON output for backward API compatibility (`tests/test_healthcare_platform.py`).
2. **External IG / Terminology Server Validation:** Local `fhir.resources.R4B` validation does **not** run the external HL7 FHIR Java Validator against the downloadable **NRCES ABDM India IG (`in.nrces.ndhm.fhir.r4`)** StructureDefinitions or live external ValueSet expansion servers.
3. **Custom Extension URLs:** Extensions such as `http://ayushbridge.org/fhir/mapping-confidence` are local project extension URIs, not published HL7/NRCES registry extensions.
