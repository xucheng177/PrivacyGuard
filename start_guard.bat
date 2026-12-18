@echo off
setlocal
call "%~dp0_pg_env.cmd"
if not defined PG_PYHOME goto :bad
if not exist "%PG_PYHOME%\pythonw.exe" goto :bad
start "" "%PG_PYHOME%\pythonw.exe" "%PG_ROOT%privacy_guard.py" --config "%PG_ROOT%config.json"
exit /b 0
:bad
echo [PrivacyGuard] Python runtime not found. Check .venv\pyvenv.cfg or reinstall the dependencies.
pause
exit /b 1
