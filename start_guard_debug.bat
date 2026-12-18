@echo off
setlocal
chcp 65001 >nul
call "%~dp0_pg_env.cmd"
if not defined PG_PYHOME goto :bad
cd /d "%~dp0"
"%PG_PYHOME%\python.exe" "%PG_ROOT%privacy_guard.py" --config "%PG_ROOT%config.json"
echo.
pause
exit /b 0
:bad
echo [PrivacyGuard] Python runtime not found.
pause
exit /b 1
