@echo off
setlocal
title AYUSHBridge Healthcare Platform
cd /d "%~dp0"

echo =========================================================================
echo   AYUSHBridge: FHIR R4 Dual-Coding ^& Terminology Mapping Platform
echo =========================================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Python virtual environment not found at ".venv\Scripts\python.exe".
    echo Run setup: python -m venv .venv ^&^& .venv\Scripts\pip install -r requirements.txt
    pause
    exit /b 1
)

echo [1/4] Verifying all required Python dependencies...
".venv\Scripts\python.exe" -c "import fastapi, uvicorn, cryptography, jwt, pydantic, pymongo, dotenv, httpx, xlrd, multipart, pymupdf, PIL, rapidocr_onnxruntime, numpy, fhir.resources" 2>nul
if errorlevel 1 (
    echo [WARN] Missing dependencies detected. Attempting installation from requirements.txt...
    where uv >nul 2>&1
    if not errorlevel 1 (
        uv pip install --python .venv\Scripts\python.exe -r requirements.txt
    ) else (
        ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    )
    ".venv\Scripts\python.exe" -c "import fastapi, uvicorn, cryptography, jwt, pydantic, pymongo, dotenv, httpx, xlrd, multipart, pymupdf, PIL, rapidocr_onnxruntime, numpy, fhir.resources" 2>nul
    if errorlevel 1 (
        echo [ERROR] Dependency verification failed. Install packages via:
        echo         uv pip install --python .venv\Scripts\python.exe -r requirements.txt
        pause
        exit /b 1
    )
)

echo [1b/4] Validating database schema and startup readiness...
".venv\Scripts\python.exe" -c "from backend.data.healthcare_db import ensure_runtime_schema; ensure_runtime_schema()"
if errorlevel 1 (
    echo [ERROR] SQLite runtime schema check failed. Verify data/ayushbridge.db permissions.
    pause
    exit /b 1
)

echo [2/4] Checking port 8080 availability...
netstat -ano | findstr ":8080 " | findstr "LISTENING" >nul 2>&1
if not errorlevel 1 (
    echo [ERROR] Port 8080 is already in use by another process:
    netstat -ano | findstr ":8080 " | findstr "LISTENING"
    echo Close that process first or stop any existing AYUSHBridge window, then retry.
    pause
    exit /b 1
)

echo [3/4] Starting AYUSHBridge API server (backend.main:app on 127.0.0.1:8080)...
start "AYUSHBridge Backend Server" /min ".venv\Scripts\python.exe" -m uvicorn backend.main:app --host 127.0.0.1 --port 8080

echo [4/4] Waiting for server readiness on http://127.0.0.1:8080/health ...
powershell -NoProfile -Command ^
  "$ok=$false; for($i=0; $i -lt 30; $i++){ try { $r=Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:8080/health; if($r.StatusCode -eq 200){ $ok=$true; break } } catch {}; Start-Sleep -Milliseconds 500 }; if(-not $ok){ exit 1 }"
if errorlevel 1 (
    echo [ERROR] Server did not become healthy within 15 seconds. Check the backend window for errors.
    pause
    exit /b 1
)

echo.
echo   User Portal Sign-In : http://127.0.0.1:8080/
echo   Admin Portal        : http://127.0.0.1:8080/admin
echo   Interactive Docs    : http://127.0.0.1:8080/docs
echo.
start "" "http://127.0.0.1:8080/"
echo AYUSHBridge is running cleanly. You may close this launcher or minimize the backend window.
pause
