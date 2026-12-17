@echo off
setlocal
title Patch Atlas satellite shot check
rem Drag a captures folder (e.g. Exports\captures\chernarusplus) onto this file.
rem It checks every shot against its neighbours and opens qa\report.html.
rem Then it offers to set the bad shots aside, so the next export (or capture) takes them again.
set "HERE=%~dp0"
set "PY=py -3"
where py >nul 2>nul || set "PY=python"
set "CAP=%~1"
if "%CAP%"=="" set /p "CAP=Captures folder (drag it here): "
set "CAP=%CAP:"=%"
%PY% -c "import numpy, PIL" 2>nul || %PY% -m pip install --user numpy pillow
%PY% "%HERE%map_capture.py" check --captures "%CAP%" --open
if errorlevel 2 (
  echo.
  choice /M "Set the bad shots aside so the next capture takes them again"
  if not errorlevel 2 %PY% "%HERE%map_capture.py" retake --captures "%CAP%"
)
pause
