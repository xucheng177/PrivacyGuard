@echo off
setlocal
cd /d "%~dp0"

if exist "config.json" goto :have_config
if not exist "config.example.json" goto :missing_config
copy /Y "config.example.json" "config.json" >nul
:have_config

if exist ".venv\Scripts\python.exe" goto :install_deps
echo Creating Python 3.12 virtual environment...
py -3.12 -m venv .venv
if errorlevel 1 goto :failed

:install_deps
echo Installing dependencies from requirements.txt...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :failed
echo Downloading the optional third-party pose model...
".venv\Scripts\python.exe" tools\fetch_model.py
if errorlevel 1 goto :failed
echo.
echo Setup complete. Edit config.json if needed, then run start_guard.bat
pause
exit /b 0
:missing_config
echo config.example.json is missing.
pause
exit /b 1
:failed
echo.
echo Setup failed. Check Python 3.12 availability and the messages above.
pause
exit /b 1
