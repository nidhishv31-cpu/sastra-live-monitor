@echo off
setlocal
set "SASTRA_PYTHON=%~dp0.venv\Scripts\python.exe"
set "SASTRA_ELECTRON=%~dp0desktop\node_modules\electron\dist\electron.exe"
if not exist "%SASTRA_PYTHON%" (
    echo The Python environment is missing. See README.md for setup.
    pause
    exit /b 1
)
if not exist "%SASTRA_ELECTRON%" (
    echo The Electron runtime is missing. See README.md for setup.
    pause
    exit /b 1
)
if not exist "%~dp0desktop\dist\index.html" (
    echo The dashboard has not been built. See README.md for setup.
    pause
    exit /b 1
)
start "" "%SASTRA_ELECTRON%" "%~dp0desktop"
