@echo off
rem Click and forget: run this once Describe_Forever.bat has finished. The local AI gives every
rem described object 10-15 extra search words (other names, British/American words, player slang,
rem what it's for, where you'd find it), so the Object Finder finds it more often. Every few hours
rem the new words are added to the Object Finder on GitHub. It stops by itself when done.
rem
rem   - Leave the PC plugged in. It won't go to sleep while this runs (the screen can turn off).
rem   - To stop early: create a file called STOP_DESCRIBE.txt in tools\object-search. It uploads
rem     what it has and stops. Closing this window also stops it; nothing finished is lost.
rem   - Run it again any time to carry on. Finished objects are never redone.
rem   - Everything it does is written to tools\object-search\add_search_words.log
rem
rem Settings (change and save if you like):
rem   MODEL         qwen2.5vl:7b is already downloaded for the descriptions; qwen2.5vl:3b is quicker
rem   UPDATE_HOURS  how often the Object Finder is updated with the new words
rem   PUSH          1 = upload to GitHub, 0 = only rebuild on this PC
set "MODEL=qwen2.5vl:7b"
set "UPDATE_HOURS=3"
set "PUSH=1"
set "JOB=words"

title Object Finder - extra search words
setlocal
cd /d "%~dp0..\..\.."
if not exist "tools\object-search\describe_images.py" (
  echo This file must stay in tools\object-search\studio inside the Patch Atlas repo folder.
  pause & exit /b 1
)

where python >NUL 2>NUL || (
  echo Python isn't installed. Install it from https://www.python.org/downloads/ ^(tick "Add python.exe to PATH"^),
  echo then double-click this file again.
  pause & exit /b 1
)
where git >NUL 2>NUL || (
  echo Note: Git for Windows isn't installed, so the descriptions are made but not uploaded.
  echo Install it from https://git-scm.com/download/win to upload them automatically.
  echo.
)

python -c "import PIL, numpy, torch, transformers" 2>NUL || (
  echo Installing the Python packages it needs ^(one time, a few minutes^)...
  python -m pip install --upgrade Pillow numpy transformers
  python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
)

where git >NUL 2>NUL && (
  echo Getting the latest version of the scripts...
  git pull --rebase --autostash || echo Couldn't update, carrying on with this version.
  echo.
)

python tools\object-search\describe_forever.py
echo.
pause
