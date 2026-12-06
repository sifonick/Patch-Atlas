@echo off
rem Photographs every object that has no studio picture yet - all categories: buildings, plants,
rem rocks, vehicles, animals, clothing, weapons, gear, water and the rest - in batches of 200,
rem one batch after another until everything has been tried. After each batch the pictures go
rem into the Object Finder and are uploaded to GitHub, so Patch Atlas fills up as it runs.
rem Objects that won't spawn or come back blank are tried twice, then skipped (they keep their
rem older picture on the website). With two PCs set up (Set_Up_This_PC.bat) each does its half.
rem
rem To stop: create a file called STOP.txt in this folder. The run finishes the batch it is on,
rem uploads it, and stops. (Closing this window stops at once; the batch in progress is lost.)
rem Leave the PC alone while it runs: anything covering the DayZ window ends up in the pictures.
setlocal
set "HERE=%~dp0"
cd /d "%~dp0..\..\.."
if exist "%HERE%STOP.txt" del "%HERE%STOP.txt"
set BATCH=0
set FAILS=0
set STALLED=0
:loop
if exist "%HERE%STOP.txt" goto stopped
set /a BATCH+=1
echo.
echo ==================== Batch %BATCH% (%DATE% %TIME:~0,5%) ====================
python tools\object-search\studio\run_batch.py 200 --only all --push --check-progress
set RC=%ERRORLEVEL%
rem 10 = nothing left, 11 = the studio reported nothing at all, 12 = upload failed (pictures kept)
rem 13 = batch recorded results, but no object was resolved
if %RC% EQU 13 goto stalled
if %RC% EQU 10 goto done
if %RC% EQU 11 goto noprogress
if %RC% NEQ 0 goto failed
set FAILS=0
set STALLED=0
goto loop
:stalled
set FAILS=0
set /a STALLED+=1
if %STALLED% GEQ 2 goto stalledout
echo No new objects completed. Trying once more in case this was a first failed attempt.
goto loop
:stalledout
echo Two batches in a row did not advance the photo queue. Saved pictures were kept.
echo Check pa_studio_log.txt before restarting.
goto end
:failed
set /a FAILS+=1
if %FAILS% GEQ 3 goto gaveup
echo The batch stopped with an error. Trying again in 30 seconds...
timeout /t 30 /nobreak >NUL
goto loop
:noprogress
echo The studio didn't report a single object in that batch, so the run has stopped.
echo Check that DayZ starts and shows objects (see %%LOCALAPPDATA%%\DayZ\pa_studio_log.txt).
goto end
:done
echo.
echo Every object has now been tried on this PC. Finished after %BATCH% batches.
echo Objects that wouldn't spawn or came back blank keep their older picture.
echo (With two PCs set up, the other PC may still be working on its half.)
goto end
:stopped
del "%HERE%STOP.txt"
echo.
echo Stopped because STOP.txt was found. Run this again to carry on where it left off.
goto end
:gaveup
echo.
echo Three batches in a row stopped with an error, so the run has stopped. Send Claude a screenshot.
:end
pause
