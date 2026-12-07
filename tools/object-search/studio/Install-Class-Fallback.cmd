@echo off
setlocal
python "%~dp0install_fallback.py"
set "rc=%errorlevel%"
if "%rc%"=="0" echo Class fallback is installed. Start your usual capture batch.
pause
exit /b %rc%
