@echo off
cd /d "%~dp0"

rem Find a real Python. "py" (the official launcher) is tried first because the
rem plain "python" command is often just a Microsoft Store placeholder.
set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY python --version >nul 2>&1 && set "PY=python"
if not defined PY python3 --version >nul 2>&1 && set "PY=python3"

if not defined PY goto :nopython

echo Using: %PY%
echo.
echo Installing what the bot needs (first time takes a minute)...
%PY% -m pip install -r requirements.txt
if errorlevel 1 (
    rem pip can fail just because the internet is down. If everything is already installed, carry on.
    %PY% -c "import discord, PIL, numpy, cv2, dotenv" >nul 2>&1
    if errorlevel 1 goto :pipfailed
    echo.
    echo Could not check for updates - no internet? Everything needed is already installed, so starting anyway.
)

echo.
echo Starting the bot. Leave this window open. Press Ctrl+C to stop it.
%PY% bot.py
echo.
echo The bot has stopped.
pause
exit /b 0

:nopython
echo.
echo ===== Python isn't installed (or Windows only has the Store placeholder) =====
echo.
echo  1. Go to https://www.python.org/downloads/ and download Python 3.12 or 3.13
echo  2. Run the installer and TICK "Add python.exe to PATH" on the first screen
echo  3. Close this window and double-click start.bat again
echo.
pause
exit /b 1

:pipfailed
echo.
echo ===== Installing the requirements failed =====
echo If the error mentions numpy, opencv or pillow "no matching distribution",
echo your Python is probably too new for them. Install Python 3.12 or 3.13
echo from python.org and run start.bat again.
echo.
pause
exit /b 1
