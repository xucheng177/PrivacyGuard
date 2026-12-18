@echo off
rem Sets PG_ROOT and PG_PYHOME. PG_PYHOME is the base CPython folder from .venv\pyvenv.cfg.
set "PG_ROOT=%~dp0"
set "PG_PYHOME="
for /f "usebackq tokens=1,* delims==" %%A in ("%PG_ROOT%.venv\pyvenv.cfg") do if /i "%%A"=="home " set "PG_PYHOME=%%B"
if defined PG_PYHOME for /f "tokens=* delims= " %%C in ("%PG_PYHOME%") do set "PG_PYHOME=%%C"
exit /b 0
