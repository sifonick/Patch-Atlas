@echo off
setlocal
python "%~dp0gear_closeup.py" %*
set "result=%errorlevel%"
pause
exit /b %result%
