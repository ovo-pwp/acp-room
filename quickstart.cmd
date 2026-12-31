@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if exist "runtime\python.exe" (
  "runtime\python.exe" -B -X utf8 quickstart.py %*
) else if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -B -X utf8 quickstart.py %*
) else (
  where py.exe >nul 2>nul
  if not errorlevel 1 (
    py -3 -B -X utf8 quickstart.py %*
  ) else (
    python -B -X utf8 quickstart.py %*
  )
)
set "result=%errorlevel%"
popd
if not "%result%"=="0" (
  echo ACP Room could not start. Use the Windows x64 portable ZIP, or install Python 3.10+ for the source ZIP.
  if not defined ACP_NO_PAUSE pause
)
exit /b %result%
