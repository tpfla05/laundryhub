@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo Set up backend\.venv first. See backend\README.md.
    popd
    exit /b 1
)
".venv\Scripts\python.exe" -m app.dev_server %*
set "backend_exit_code=%errorlevel%"
popd
exit /b %backend_exit_code%
