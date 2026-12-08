"""
Forwarding proxy layer for app/ -> backend/
Ensures single unified backend architecture and avoids diverging codebases.
"""

import os

modules = [
    ("app/__init__.py", "from backend import *"),
    ("app/config.py", "from backend.config import *"),
    ("app/main.py", "from backend.main import *"),
    ("app/models/__init__.py", "from backend.models import *"),
    ("app/models/fhir.py", "from backend.models.fhir import *"),
    ("app/models/terminology.py", "from backend.models.terminology import *"),
    ("app/services/__init__.py", "from backend.services import *"),
    ("app/services/terminology_engine.py", "from backend.services.terminology_engine import *"),
    ("app/services/dual_coding_service.py", "from backend.services.dual_coding_service import *"),
    ("app/services/security.py", "from backend.services.security import *"),
    ("app/data/__init__.py", "from backend.data import *"),
    ("app/data/healthcare_db.py", "from backend.data.healthcare_db import *"),
    ("app/routers/__init__.py", "from backend.routers import *"),
    ("app/routers/auth.py", "from backend.routers.auth import *"),
    ("app/routers/patients.py", "from backend.routers.patients import *"),
    ("app/routers/search.py", "from backend.routers.search import *"),
    ("app/routers/condition.py", "from backend.routers.condition import *"),
    ("app/routers/fhir_terminology.py", "from backend.routers.fhir_terminology import *"),
    ("app/routers/verifications.py", "from backend.routers.verifications import *"),
    ("app/routers/analytics.py", "from backend.routers.analytics import *"),
    ("app/routers/ai_lab.py", "from backend.routers.ai_lab import *"),
    ("app/routers/ai_assistant.py", "from backend.routers.ai_assistant import *"),
    ("app/routers/billing.py", "from backend.routers.billing import *"),
]

for file_path, content in modules:
    os.makedirs(os.path.dirname(file_path), exist_ok=True)
    with open(file_path, "w", encoding="utf-8") as f:
        f.write(f'"""Canonical forwarder to backend module"""\n{content}\n')

print(f"[Unified Backend] Linked {len(modules)} app/ modules to backend/.")
