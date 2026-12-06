@echo off
rem Backfill objects that have no PA Studio badge. Existing photos are not retaken.
rem Uses this PC's configured share. Keep other capture scripts closed on this PC.
rem To stop cleanly, create STOP.txt next to this file while it is running.
setlocal
set "HERE=%~dp0"
cd /d "%HERE%..\..\.."
if exist "%HERE%STOP.txt" goto stopped
:loop
python tools\object-search\studio\run_batch.py 200 --missing-set studio --push
set RC=%ERRORLEVEL%
if exist "%HERE%STOP.txt" goto stopped
if "%RC%"=="10" goto done
if not "%RC%"=="0" goto error
goto loop
:done
set RC=0
echo Finished this PC's missing Studio photo queue. Unspawnable items were left untagged.
goto end
:stopped
set RC=0
del "%HERE%STOP.txt"
echo Stopped after finishing and saving the current batch.
goto end
:error
echo Capture stopped with code %RC%. Any images already saved are still on this PC.
:end
pause
exit /b %RC%
