@echo off
setlocal
set "REPO_ROOT=%~dp0.."
if exist "%REPO_ROOT%\.venv\Scripts\pythonw.exe" (
    start "" /D "%REPO_ROOT%" "%REPO_ROOT%\.venv\Scripts\pythonw.exe" -m tools.run_viewer %*
    exit /b 0
)
if exist "%REPO_ROOT%\.venv\Scripts\python.exe" (
    "%REPO_ROOT%\.venv\Scripts\python.exe" -m tools.run_viewer %*
    exit /b %ERRORLEVEL%
)
python -m tools.run_viewer %*
