@echo off
setlocal
title Patch Atlas satellite shot check
rem Drag a captures folder (e.g. Exports\captures\chernarusplus) onto this file.
rem It checks every shot against its neighbours, then opens the review: the whole stitched map
rem with the shot grid, where you mark bad shots and set them aside for the next capture to retake.
set "HERE=%~dp0"
set "PY=py -3"
where py >nul 2>nul || set "PY=python"
set "CAP=%~1"
if "%CAP%"=="" set /p "CAP=Captures folder (drag it here): "
set "CAP=%CAP:"=%"
%PY% -c "import numpy, PIL" 2>nul || %PY% -m pip install --user numpy pillow
%PY% "%HERE%map_capture.py" check --captures "%CAP%"
echo.
echo Opening the review: the whole map with the shot grid. Click bad cells to mark them,
echo then "Set aside for retake". The next export (or capture) takes those shots again.
%PY% "%HERE%sat_review.py" "%CAP%" --window
pause
