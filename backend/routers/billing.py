"""
AYUSHBridge Commercialization, Billing, Multi-Tenancy & API Key Management Router
Implements the 4 core monetization streams:
1. Terminology/Coding API (SaaS for EHR/HIS Vendors): Free (1k), Pro (50k @ ₹3,999/mo), Enterprise
2. Clinic Cloud Workspace: Per-practitioner dual-coding EHR (₹699 - ₹1,299/practitioner/month)
3. Institutional Campus License: AYUSH Medical Colleges & Research Labs (₹1.5L - ₹3.5L/year)
4. ABDM/FHIR Implementation & Custom Crosswalk Services

Also manages API Key provisioning, quota enforcement, and competitive differentiation matrix.
"""

import sqlite3
import time
from typing import List, Optional
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
from backend.data.healthcare_db import DB_PATH
from backend.services.security import generate_api_key, get_current_user, require_roles

router = APIRouter(
    prefix="/billing",
    tags=["Commercialization, Billing & API Keys"],
    dependencies=[Depends(get_current_user)],
)


class ApiKeyCreateRequest(BaseModel):
    name: str
    monthly_quota: Optional[int] = 50000


class ApiKeyResponse(BaseModel):
    id: str
    tenant_id: str
    name: str
    key_prefix: str
    raw_key: Optional[str] = None  # Only returned upon initial generation
    monthly_quota: int
    calls_count: int
    is_active: bool
    created_at: str
    last_used_at: Optional[str] = None


class PlanUpgradeRequest(BaseModel):
    tier: str  # free, pro, enterprise
    plan_name: str
    practitioner_seats: Optional[int] = 5


# --- 1. Commercial Pricing Plans ---
@router.get("/plans", summary="Commercial SaaS Pricing & Monetization Streams")
async def get_commercial_plans():
    return {
        "status": "success",
        "currency": "INR (₹)",
        "streams": [
            {
                "id": "stream_api",
                "name": "Stream 1: Terminology & Dual-Coding API (SaaS)",
                "target_audience": "Hospital Information Systems (HIS), EHR Vendors, ABDM Mobile Apps",
                "billing_model": "Monthly Subscription by API Call Volume",
                "tiers": [
                    {
                        "tier": "free",
                        "title": "Community Sandbox",
                        "price": 0,
                        "interval": "forever",
                        "monthly_quota": 1000,
                        "features": [
                            "1,000 Terminology & FHIR translate calls/month",
                            "FTS5 Search across 7,358 NAMASTE Morbidity codes",
                            "Basic WHO ICD-11 TM2 mappings",
                            "Community support forum"
                        ]
                    },
                    {
                        "tier": "pro",
                        "title": "Clinical Growth (Pro API)",
                        "price": 3999,
                        "interval": "month",
                        "monthly_quota": 50000,
                        "recommended": True,
                        "features": [
                            "50,000 API calls/month (₹0.08 per extra call)",
                            "Real-time FHIR R4 NRCES Condition generation",
                            "Tri-Code Matrix (NAMASTE + TM2 + MMS)",
                            "Sub-5ms response SLA & 99.9% uptime",
                            "3 Production API Keys with usage metering",
                            "Standard email & WhatsApp developer support"
                        ]
                    },
                    {
                        "tier": "enterprise",
                        "title": "Hospital Network / Enterprise",
                        "price": 24999,
                        "interval": "month",
                        "monthly_quota": 500000,
                        "features": [
                            "500,000+ API calls/month (Custom pooling)",
                            "Dedicated isolated tenant database instance",
                            "Custom crosswalk curation & bulk batch coding",
                            "Unlimited API Keys & IP whitelisting",
                            "24/7 dedicated clinical terminology informatics support",
                            "ABDM M1, M2, M3 Sandbox & Production audit assistance"
                        ]
                    }
                ]
            },
            {
                "id": "stream_clinic",
                "name": "Stream 2: Clinic Dual-Coding Workspace",
                "target_audience": "AYUSH Clinics, Wellness Centers, Polyclinics",
                "billing_model": "Per Practitioner per Month",
                "pricing": [
                    {"plan": "Solo Practitioner", "price": 699, "interval": "practitioner/month", "features": ["1 Practitioner seat", "Longitudinal EHR dual-coding", "ABHA patient registration", "FHIR Condition PDF export"]},
                    {"plan": "Multi-Specialty Clinic", "price": 1299, "interval": "practitioner/month", "features": ["Up to 10 Practitioner seats", "Integrated Allopathic + AYUSH crosswalks", "Bulk FHIR Bundle export", "Clinical audit log reporting"]}
                ]
            },
            {
                "id": "stream_institutional",
                "name": "Stream 3: Institutional Campus License",
                "target_audience": "AYUSH Medical Colleges, Ayurvedic Universities & Research Groups",
                "billing_model": "Annual Institutional License (₹1,50,000 - ₹3,50,000 / year)",
                "features": [
                    "Full AI Evaluation Lab access for academic thesis & peer-reviewed research",
                    "Custom terminology curator governance workstation",
                    "Unlimited faculty and postgraduate student accounts",
                    "Ground-truth benchmark test suite & algorithm calibration tools",
                    "Annual compliance and updates for WHO ICD-11 releases"
                ]
            },
            {
                "id": "stream_services",
                "name": "Stream 4: Professional ABDM & FHIR Integration Services",
                "target_audience": "Tertiary Hospitals & Healthcare Software Vendors",
                "billing_model": "Project / Fixed Milestone Engagement",
                "offerings": [
                    {"service": "ABDM Milestone Integration (M1, M2, M3)", "scope": "Turnkey certification readiness for Ayushman Bharat Digital Mission"},
                    {"service": "Legacy EHR Data Migration", "scope": "Automated batch translation of legacy free-text diagnoses to NAMASTE & ICD-11 TM2"},
                    {"service": "Custom Hospital Formularies & Ontologies", "scope": "Development of specialized institutional ConceptMaps and localized sub-terms"}
                ]
            }
        ]
    }


# --- 2. Competitive Differentiation Matrix (vs. Govt Basic NAMASTE Portal) ---
@router.get("/competitive-matrix", summary="Competitive Differentiation: Government Portal vs. AYUSHBridge")
async def get_competitive_matrix():
    return {
        "status": "success",
        "market_context": "Why clients and hospital software vendors pay for AYUSHBridge instead of querying the raw government NAMASTE website",
        "dimensions": [
            {
                "capability": "Underlying Codes",
                "government_portal": "Raw static lookup table of NAMASTE morbidity codes",
                "ayushbridge_platform": "Ingests all 7,358 NAMASTE codes + 1,120 WHO ICD-11 Chapter 26 TM2 concepts + Biomedical MMS crosswalks",
                "commercial_advantage": "Complete Tri-Code alignment (NAMASTE ↔ TM2 ↔ MMS) in a unified model"
            },
            {
                "capability": "EHR & ABDM Interoperability",
                "government_portal": "No FHIR generator; manual copy-paste of text codes into local EHR",
                "ayushbridge_platform": "Native HL7 FHIR R4 Condition, ConceptMap & Patient Document Bundle generator conforming to NRCES specifications",
                "commercial_advantage": "Automates ABDM M1/M2/M3 certification for hospitals in days instead of months"
            },
            {
                "capability": "AI Matching & Transliteration",
                "government_portal": "Exact spelling search only; fails on English phonetic typing or dialect variants",
                "ayushbridge_platform": "Hybrid multi-stage AI search (FTS5 + Trigram Sørensen-Dice + Native Devanagari/Tamil/Arabic + Semantic Definition matching) with 95% Top-1 accuracy",
                "commercial_advantage": "Clinicians find diagnoses in seconds using natural language, phonetic typing, or regional terms"
            },
            {
                "capability": "Dual-Coding Architecture",
                "government_portal": "Forces either traditional OR modern coding (binary choice)",
                "ayushbridge_platform": "Non-overwriting parallel dual-coding: preserves original Ayurvedic/Unani/Siddha diagnosis while attaching international WHO codes",
                "commercial_advantage": "Protects traditional medical identity while enabling international insurance billing"
            },
            {
                "capability": "Governance & Quality Assurance",
                "government_portal": "No human-in-the-loop review workflow or dispute resolution",
                "ayushbridge_platform": "Three-stage verification queue (Pending → Under Review → Approved) with immutable audit trails",
                "commercial_advantage": "Institutional compliance and clinical safety for NABH & HIPAA accredited hospitals"
            },
            {
                "capability": "Developer API & Commercial SLA",
                "government_portal": "No public machine-to-machine REST API, no SLAs, frequent downtime",
                "ayushbridge_platform": "High-performance REST API with API keys, rate metering, 99.9% uptime SLA, and Python/JS SDKs",
                "commercial_advantage": "Enterprise EHR vendors can embed terminology mapping into their core software"
            }
        ]
    }


# --- 3. Tenant Subscription Status & Usage Metering ---
@router.get("/subscription", summary="Current Tenant Subscription & Metered API Quota")
async def get_subscription_status(current_user: dict = Depends(get_current_user)):
    tenant_id = current_user.get("tenant_id", "ten-community")
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    row = cur.execute("""
        SELECT id, name, slug, tier, plan_name, monthly_api_quota, api_calls_used, practitioner_seats, status, created_at
        FROM tenants WHERE id = ?
    """, (tenant_id,)).fetchone()
    con.close()

    if not row:
        raise HTTPException(status_code=404, detail="Tenant organization record not found.")

    monthly_quota = row[5]
    calls_used = row[6]
    usage_pct = round((calls_used / max(monthly_quota, 1)) * 100, 1)

    return {
        "status": "success",
        "tenant": {
            "id": row[0],
            "name": row[1],
            "slug": row[2],
            "tier": row[3],
            "plan_name": row[4],
            "practitioner_seats": row[7],
            "organization_status": row[8],
            "member_since": row[9]
        },
        "metering": {
            "monthly_quota": monthly_quota,
            "calls_used_this_month": calls_used,
            "calls_remaining": max(monthly_quota - calls_used, 0),
            "usage_percentage": min(usage_pct, 100.0),
            "quota_exceeded": calls_used >= monthly_quota
        }
    }


# --- 4. Plan Upgrade Endpoint ---
@router.post("/upgrade", summary="Upgrade Tenant Plan / Subscription Tier")
async def upgrade_tenant_plan(req: PlanUpgradeRequest, current_user: dict = Depends(require_roles(["admin"]))):
    tenant_id = current_user.get("tenant_id", "ten-community")
    
    quotas = {
        "free": 1000,
        "pro": 50000,
        "enterprise": 500000
    }
    new_quota = quotas.get(req.tier.lower(), 50000)

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("""
        UPDATE tenants
        SET tier = ?, plan_name = ?, monthly_api_quota = ?, practitioner_seats = ?
        WHERE id = ?
    """, (req.tier.lower(), req.plan_name, new_quota, req.practitioner_seats, tenant_id))
    
    # Log in audit trail
    cur.execute("""
        INSERT INTO audit_logs (tenant_id, timestamp, user_id, user_name, user_role, action, details, entity_type, entity_id)
        VALUES (?, ?, ?, ?, ?, 'PLAN_UPGRADE', ?, 'Tenant', ?)
    """, (tenant_id, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), current_user["id"], current_user["full_name"], current_user["role"], f"Upgraded organization to {req.plan_name} ({req.tier.upper()}) with {new_quota:,} monthly quota.", tenant_id))

    con.commit()
    con.close()

    return {
        "status": "success",
        "message": f"Successfully updated subscription to {req.plan_name} ({req.tier.upper()}).",
        "new_quota": new_quota,
        "practitioner_seats": req.practitioner_seats
    }


# --- 5. API Key Management (List, Generate, Revoke) ---
@router.get("/api-keys", response_model=List[ApiKeyResponse], summary="List Active API Keys for Current Tenant")
async def list_api_keys(current_user: dict = Depends(get_current_user)):
    tenant_id = current_user.get("tenant_id", "ten-community")
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    rows = cur.execute("""
        SELECT id, tenant_id, name, key_prefix, monthly_quota, calls_count, is_active, created_at, last_used_at
        FROM api_keys
        WHERE tenant_id = ?
        ORDER BY created_at DESC
    """, (tenant_id,)).fetchall()
    con.close()

    return [
        ApiKeyResponse(
            id=r[0],
            tenant_id=r[1],
            name=r[2],
            key_prefix=r[3],
            monthly_quota=r[4],
            calls_count=r[5],
            is_active=bool(r[6]),
            created_at=r[7],
            last_used_at=r[8]
        )
        for r in rows
    ]


@router.post("/api-keys", response_model=ApiKeyResponse, summary="Provision New Production API Key")
async def create_new_api_key(req: ApiKeyCreateRequest, current_user: dict = Depends(get_current_user)):
    tenant_id = current_user.get("tenant_id", "ten-community")
    user_id = current_user["id"]

    raw_key, prefix, key_hash = generate_api_key(tenant_id)
    key_id = f"apk-{int(time.time() * 1000) % 1000000}"
    created_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    quota = req.monthly_quota or 50000

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("""
        INSERT INTO api_keys (id, tenant_id, user_id, name, key_prefix, key_hash, monthly_quota, calls_count, is_active, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, 0, 1, ?)
    """, (key_id, tenant_id, user_id, req.name.strip(), prefix, key_hash, quota, created_at))
    con.commit()
    con.close()

    return ApiKeyResponse(
        id=key_id,
        tenant_id=tenant_id,
        name=req.name.strip(),
        key_prefix=prefix,
        raw_key=raw_key,  # Returned only once upon generation
        monthly_quota=quota,
        calls_count=0,
        is_active=True,
        created_at=created_at
    )


@router.delete("/api-keys/{key_id}", summary="Revoke / Deactivate API Key")
async def revoke_api_key(key_id: str, current_user: dict = Depends(get_current_user)):
    tenant_id = current_user.get("tenant_id", "ten-community")
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    
    row = cur.execute("SELECT id FROM api_keys WHERE id = ? AND tenant_id = ?", (key_id, tenant_id)).fetchone()
    if not row:
        con.close()
        raise HTTPException(status_code=404, detail="API key not found or does not belong to your organization.")
        
    cur.execute("UPDATE api_keys SET is_active = 0 WHERE id = ?", (key_id,))
    con.commit()
    con.close()

    return {
        "status": "success",
        "message": f"API Key {key_id} has been revoked and can no longer authenticate requests."
    }
