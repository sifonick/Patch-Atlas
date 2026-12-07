@echo off
setlocal
cd /d "%~dp0..\..\.." || exit /b 1
set "REPORT=%~1"
if defined REPORT goto menu
set /p "REPORT=Excel or CSV path (Enter to find the standard progress report): "
:menu
set "REPORT=%REPORT:"=%"
echo P: Plan only. No game or workbook changes.
echo T: Retake up to 6 jobs. Save local photos and update the workbook.
echo R: Retake all eligible jobs. Save local photos and update the workbook.
echo Stop other capture batches, close Excel and leave DayZ closed before T or R.
choice /C PTR /N /M "Pick P, T or R: "
set "CHOICE=%ERRORLEVEL%"
if "%CHOICE%"=="1" python tools\object-search\studio\retake_report.py --report "%REPORT%" --plan
if "%CHOICE%"=="2" python tools\object-search\studio\retake_report.py --report "%REPORT%" --limit 6
if "%CHOICE%"=="3" python tools\object-search\studio\retake_report.py --report "%REPORT%"
pause
