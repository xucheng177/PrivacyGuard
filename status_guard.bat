@echo off
setlocal
chcp 65001 >nul
call "%~dp0_pg_env.cmd"
if not defined PG_PYHOME goto :bad
"%PG_PYHOME%\python.exe" "%PG_ROOT%privacy_guard.py" --status
echo.
pause
exit /b 0
:bad
echo [PrivacyGuard] Python runtime not found.
pause
exit /b 1
