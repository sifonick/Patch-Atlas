@echo off
setlocal
title Patch Atlas satellite review
rem Drag a captures folder (e.g. Exports\captures\chernarusplus) onto this file.
rem The whole stitched map opens in your browser. Click the squares that look wrong, then
rem press Save and continue. It then offers to set those shots aside, so the next export
rem (or capture) takes them again.
set "HERE=%~dp0"
set "PY=py -3"
where py >nul 2>nul || set "PY=python"
set "CAP=%~1"
if "%CAP%"=="" set /p "CAP=Captures folder (drag it here): "
set "CAP=%CAP:"=%"
%PY% -c "import numpy, PIL" 2>nul || %PY% -m pip install --user numpy pillow
%PY% "%HERE%map_capture.py" review --captures "%CAP%" --wait
if not exist "%CAP%\qa\retake.txt" goto end
for %%A in ("%CAP%\qa\retake.txt") do if %%~zA==0 goto end
echo.
choice /M "Set the marked shots aside so the next capture takes them again"
if not errorlevel 2 %PY% "%HERE%map_capture.py" retake --captures "%CAP%"
:end
pause
