@echo off
rem Tower v2.4 candidate. Double-click to start. Quit from the pill's or the tray icon's right-click menu.
rem No console window stays behind: pythonw is used when it exists, and the script re-launches itself windowless otherwise.
setlocal
set "UI=%~dp0tower_ui_v24.py"
rem The probe really starts Tcl/Tk (no window is shown). "import tkinter" alone also passes on a Python whose Tcl files are missing.
set "PROBE=import tkinter;r=tkinter.Tk();r.withdraw();r.destroy()"
set "PY="
if defined MAILROOM_PYTHON (
  "%MAILROOM_PYTHON%" -c "%PROBE%" >nul 2>nul && set PY="%MAILROOM_PYTHON%"
)
if not defined PY (
  for %%C in ("py -3" "python" "py -3.12" "py -3.13" "py -3.11") do if not defined PY (
    %%~C -c "%PROBE%" >nul 2>nul && set "PY=%%~C"
  )
)
if not defined PY (
  for %%P in (
    "%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
    "%LocalAppData%\Programs\Python\Python313\python.exe"
    "%LocalAppData%\Programs\Python\Python312\python.exe"
    "%LocalAppData%\Programs\Python\Python311\python.exe"
  ) do if not defined PY if exist "%%~P" (
    "%%~P" -c "%PROBE%" >nul 2>nul && set PY="%%~P"
  )
)
if not defined PY (
  echo No Python whose tkinter can start Tcl/Tk was found. Set MAILROOM_PYTHON or install Python 3 from python.org, then run this again.
  pause
  exit /b 1
)
rem PY is now either a launcher command (py -3.12) or a quoted full path. Ask it where pythonw.exe lives.
set "PYDIR="
for /f "usebackq delims=" %%D in (`call %PY% -c "import sys,os;print(os.path.dirname(sys.executable))"`) do set "PYDIR=%%D"
if not defined PYDIR goto plain
if not exist "%PYDIR%\pythonw.exe" goto plain
start "" "%PYDIR%\pythonw.exe" "%UI%" --panel web --open %*
exit /b 0
:plain
start "" /min %PY% "%UI%" --panel web --open %*
exit /b 0
