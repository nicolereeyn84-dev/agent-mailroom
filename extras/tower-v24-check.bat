@echo off
rem Wiring check for Tower v2.4: prints where every member state on the board comes from. Read-only.
setlocal
chcp 65001 >nul
set "UI=%~dp0tower_ui_v24.py"
set "PY="
if defined MAILROOM_PYTHON set PY="%MAILROOM_PYTHON%"
if not defined PY (
  for %%C in ("py -3" "python" "py -3.12" "py -3.13" "py -3.11") do if not defined PY (
    %%~C -c "import json" >nul 2>nul && set "PY=%%~C"
  )
)
if not defined PY (
  for %%P in (
    "%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
    "%LocalAppData%\Programs\Python\Python313\python.exe"
    "%LocalAppData%\Programs\Python\Python312\python.exe"
    "%LocalAppData%\Programs\Python\Python311\python.exe"
  ) do if not defined PY if exist "%%~P" (
    "%%~P" -c "import json" >nul 2>nul && set PY="%%~P"
  )
)
if not defined PY (
  echo No Python 3 was found. Set MAILROOM_PYTHON or install Python 3 from python.org, then run this again.
  pause
  exit /b 1
)
%PY% "%UI%" --check %*
echo.
pause
