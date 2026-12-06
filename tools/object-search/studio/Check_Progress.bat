@echo off
setlocal
cd /d "%~dp0..\..\.." || exit /b 1
set "REPORT=%USERPROFILE%\Patch-Atlas-Photo-Status.csv"
python tools\object-search\studio\check_progress.py --only all --csv "%REPORT%"
if errorlevel 1 echo Could not write the photo report. If it is open in Excel, close it and run this again.
pause
