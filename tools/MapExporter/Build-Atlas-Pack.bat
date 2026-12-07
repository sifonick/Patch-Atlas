@echo off
setlocal
title Patch Atlas pack builder
rem Drag an export folder (e.g. Exports\deerisle) onto this file, or run:
rem   Build-Atlas-Pack.bat "Exports\deerisle" --tiles --map-name "Deer Isle"
rem Remember this file's folder first: "shift" below also moves %0.
set "HERE=%~dp0"
set "PY=py -3"
where py >nul 2>nul || set "PY=python"
set "EXPORT=%~1"
if "%EXPORT%"=="" set /p "EXPORT=Export folder (drag it here): "
set "EXPORT=%EXPORT:"=%"
shift
%PY% -c "import numpy, PIL" 2>nul || %PY% -m pip install --user numpy pillow
%PY% "%HERE%build_atlas_pack.py" "%EXPORT%" %1 %2 %3 %4 %5 %6 %7 %8 %9
pause
