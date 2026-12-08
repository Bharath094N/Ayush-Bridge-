"""
Pytest configuration and isolated SQLite database fixture.
Runs before any backend modules are imported so AYUSH_DB_PATH points to a temporary
copy of data/ayushbridge.db rather than mutating the production database during tests.
"""

import os
import secrets
import shutil
import tempfile
import pytest

_ROOT_DIR = os.path.dirname(os.path.dirname(__file__))
_SRC_DB = os.path.join(_ROOT_DIR, "data", "ayushbridge.db")
_TEST_TMP_DIR = tempfile.mkdtemp(prefix="ayushbridge_pytest_")
_TEST_DB_PATH = os.path.join(_TEST_TMP_DIR, "ayushbridge_test.db")

if os.path.exists(_SRC_DB):
    shutil.copy2(_SRC_DB, _TEST_DB_PATH)

os.environ["AYUSH_DB_PATH"] = _TEST_DB_PATH
os.environ.setdefault("AYUSH_SECRET_KEY", secrets.token_urlsafe(48))
os.environ.setdefault("AYUSH_ENCRYPTION_KEY", secrets.token_urlsafe(48))
os.environ.setdefault("DEMO_MODE", "false")


@pytest.fixture(autouse=True)
def _reset_rate_limits_between_tests():
    from backend.services.security import reset_all_login_rate_limits
    reset_all_login_rate_limits()
    yield
    reset_all_login_rate_limits()


def pytest_sessionfinish(session, exitstatus):
    try:
        from backend.data.healthcare_db import close_pooled_connections
        close_pooled_connections()
    except Exception:
        pass
    shutil.rmtree(_TEST_TMP_DIR, ignore_errors=True)
