@echo off
setlocal
cd /d "%~dp0.."
set "PY=venv\Scripts\python.exe"
set "FAILED=0"

echo ============================================================
echo  Study Gen AI - full test suite
echo  Backend must be running on http://127.0.0.1:8000
echo  (unittest + LLM suites are in-process; HTTP/E2E need :8000)
echo ============================================================

%PY% -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3).getcode()==200 else 1)" >nul 2>&1
if errorlevel 1 echo [warn] backend not reachable on :8000 - start it first (run-backend.bat); HTTP/E2E suites will fail.

echo.
echo [1/5] Unit tests (in-process, temp DB)...
%PY% -m unittest discover -s tests
if errorlevel 1 set "FAILED=1"

echo.
echo [2/5] Black-box HTTP suite (live :8000)...
%PY% tests\http\test_suite.py
if errorlevel 1 set "FAILED=1"

echo.
echo [3/5] Concurrency suite (live :8000)...
%PY% tests\http\test_concurrency.py
if errorlevel 1 set "FAILED=1"

echo.
echo [4/5] LLM error/retry suite (in-process)...
%PY% tests\http\test_llm_errors.py
if errorlevel 1 set "FAILED=1"

echo.
echo [5/5] E2E smoke (live :8000)...
%PY% tests\http\e2e_full.py
if errorlevel 1 set "FAILED=1"

echo.
echo [cleanup] Removing throwaway test accounts created by the suites...
%PY% tests\cleanup_test_users.py
if errorlevel 1 echo [cleanup] warning: could not remove all throwaway accounts (see above).

echo.
if "%FAILED%"=="1" (
  echo RESULT: SOME TESTS FAILED
  exit /b 1
)
echo RESULT: ALL TESTS PASSED
exit /b 0