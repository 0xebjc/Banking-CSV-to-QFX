@echo off
REM Launch the GUI directly from source — for use on a Windows machine
REM that has Python 3.11+ installed. No build step, no .exe; useful for
REM testing or for users who already have Python on the box.
REM
REM End-users who don't have Python should run the bundled .exe
REM produced by build.bat instead.

setlocal
cd /d "%~dp0"

REM Prefer the `py` launcher (handles multiple Python versions cleanly).
set "PYTHON="
where py >nul 2>&1
if not errorlevel 1 set "PYTHON=py -3"
if "%PYTHON%"=="" (
    where python >nul 2>&1
    if not errorlevel 1 set "PYTHON=python"
)
if "%PYTHON%"=="" (
    echo ERROR: Python not found. Install Python 3.11+ from
    echo        https://www.python.org/downloads/
    pause
    exit /b 1
)

%PYTHON% src\app.py
if errorlevel 1 (
    echo.
    echo App exited with an error. Make sure Python 3.11+ is installed.
    pause
)
