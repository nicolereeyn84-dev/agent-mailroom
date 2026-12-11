@echo off
rem Windows launcher for mailroom.py: finds a working Python 3.8+ so callers do not have to.
rem Usage is the same as mailroom.py:   mailroom.cmd --root "X:\project\mailbox" check --me my-id
rem If Python lives somewhere unusual, set MAILROOM_PYTHON to the full path of python.exe once.
setlocal
set "SCRIPT=%~dp0mailroom.py"
set "TEST=import sys; sys.exit(sys.version_info < (3, 8))"

if defined MAILROOM_PYTHON (
    "%MAILROOM_PYTHON%" -c "%TEST%" >nul 2>nul && goto use_given
)
py -3 -c "%TEST%" >nul 2>nul && goto use_py
python -c "%TEST%" >nul 2>nul && goto use_python
python3 -c "%TEST%" >nul 2>nul && goto use_python3
for /d %%P in ("%LocalAppData%\Programs\Python\Python3*" "%ProgramFiles%\Python3*" "%SystemDrive%\Python3*") do (
    if exist "%%~P\python.exe" (
        "%%~P\python.exe" -c "%TEST%" >nul 2>nul && (set "MAILROOM_PYTHON=%%~P\python.exe" & goto use_given)
    )
)
rem A Python that came bundled with the Codex desktop app.
for /d %%P in ("%UserProfile%\.cache\codex-runtimes\*") do (
    if exist "%%~P\dependencies\python\python.exe" (
        "%%~P\dependencies\python\python.exe" -c "%TEST%" >nul 2>nul && (set "MAILROOM_PYTHON=%%~P\dependencies\python\python.exe" & goto use_given)
    )
)

>&2 echo No working Python 3.8+ was found.
>&2 echo   Tried: MAILROOM_PYTHON, py -3, python, python3, the usual install folders, and the Codex runtime folder.
>&2 echo   Note: on Windows, "python" may be a Microsoft Store placeholder that does not run scripts.
>&2 echo   Fix: install Python, or set MAILROOM_PYTHON to the full path of a python.exe you already have.
exit /b 9

:use_given
"%MAILROOM_PYTHON%" "%SCRIPT%" %*
exit /b %errorlevel%
:use_py
py -3 "%SCRIPT%" %*
exit /b %errorlevel%
:use_python
python "%SCRIPT%" %*
exit /b %errorlevel%
:use_python3
python3 "%SCRIPT%" %*
exit /b %errorlevel%
