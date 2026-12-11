@echo off
rem Tower v2.4 debug panel: fake data in the page, backend forced read-only. Quit any running tower pill first.
call "%~dp0tower-v24-start.bat" --debug %*
