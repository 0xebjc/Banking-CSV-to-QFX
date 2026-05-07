@echo off
REM Launch the GUI directly from source — for use on a Windows machine
REM that has Python 3.12 installed. No build step, no .exe; useful for
REM testing or for users who already have Python on the box.
REM
REM End-users who don't have Python should run the bundled .exe
REM produced by build.bat instead.

setlocal
cd /d "%~dp0"

python app.py
if errorlevel 1 (
    echo.
    echo Failed to launch. Make sure Python 3.12 is installed and on PATH.
    pause
)
