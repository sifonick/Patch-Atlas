@echo off
rem Opens the Patch Atlas Road Editor in your browser (road_editor.py).
rem Drag an export folder, a map pack folder or the Patch Atlas repo onto this file,
rem or double-click it to edit the roads of the repo this folder is in.
setlocal
set "PY=py -3"
where py >nul 2>nul || set "PY=python"
title Patch Atlas Road Editor
%PY% "%~dp0road_editor.py" %1
if errorlevel 1 pause
