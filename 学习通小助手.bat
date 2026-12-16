@echo off
setlocal
set "ASSIST_PY=%~dp0.venv\Scripts\python.exe"
if not exist "%ASSIST_PY%" (
    echo [Assist] Missing .venv. See README.md for installation instructions. 1>&2
    exit /b 1
)
"%ASSIST_PY%" -I -S "%~dpn0.pyw"
exit /b %errorlevel%
