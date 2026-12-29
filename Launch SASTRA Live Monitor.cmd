ṁ@echo off
setlocal
set "SASTRA_PYTHON=%~dp0.venv\Scripts\pythonw.exe"
if not exist "%SASTRA_PYTHON%" (
    echo The Python environment is missing. See README.md for setup.
    pause
    exit /b 1
)
start "" "%SASTRA_PYTHON%" "%~dp0sastrascan.py"
