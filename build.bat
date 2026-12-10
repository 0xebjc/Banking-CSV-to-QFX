@echo off
REM One-command build for the Windows portable .exe.
REM
REM Run this once after cloning the repo on a Windows machine that has
REM Python 3.11+ installed. Output: dist\BankingCSVtoQFX.exe — a single
REM ~20 MB self-contained executable that needs no Python on whatever
REM machine you copy it to (e.g., the thumb drive you hand off).
REM
REM   1. git clone <repo>
REM   2. cd Banking-CSV-to-QFX
REM   3. build.bat
REM   4. Copy dist\BankingCSVtoQFX.exe + accounts.ini + the working dirs
REM      onto a thumb drive. Done.

setlocal enabledelayedexpansion

REM Always run relative to the script's own directory.
cd /d "%~dp0"

REM Find a usable Python interpreter. The `py` launcher (shipped with
REM every official Windows Python installer) picks the newest installed
REM 3.x automatically, which avoids PATH-order issues when multiple
REM Pythons are installed (e.g., an old 3.7 lingering on PATH).
set "PYTHON="
where py >nul 2>&1
if not errorlevel 1 set "PYTHON=py -3"
if "%PYTHON%"=="" (
    where python >nul 2>&1
    if not errorlevel 1 set "PYTHON=python"
)
if "%PYTHON%"=="" (
    echo ERROR: No Python interpreter found. Install Python 3.11+ from
    echo        https://www.python.org/downloads/ — check "Add python.exe
    echo        to PATH" during install.
    exit /b 1
)

echo Using interpreter: %PYTHON%
%PYTHON% --version

REM Verify the selected Python is new enough (3.11 minimum — older
REM versions can't satisfy pytest's requirement).
%PYTHON% -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"
if errorlevel 1 (
    echo.
    echo ERROR: Python 3.11 or newer required. The %PYTHON% above is too old.
    echo        If you have a newer Python installed but it's not the
    echo        default, this is likely a PATH-order issue — uninstall
    echo        the old Python or use `py -3.13 -m pip ...` directly.
    exit /b 1
)

echo.
echo Bootstrapping pip ^(no-op if already installed^)...
%PYTHON% -m ensurepip --default-pip 2>nul

echo.
echo Installing build dependencies ^(offline, from .\wheels\^)...
%PYTHON% -m pip install ^
    --no-index ^
    --find-links wheels ^
    --no-warn-script-location ^
    -r requirements-dev.txt ^
    || goto :error

echo.
echo Cleaning prior builds...
if exist build rmdir /s /q build
if exist dist  rmdir /s /q dist

echo.
echo Building BankingCSVtoQFX.exe...
%PYTHON% -m PyInstaller BankingCSVtoQFX.spec || goto :error

echo.
echo =========================================================
echo  Build complete: dist\BankingCSVtoQFX.exe
echo =========================================================
echo.
echo  Copy dist\BankingCSVtoQFX.exe (plus accounts.ini if you have
echo  one) onto a thumb drive. Double-click the .exe to launch the
echo  GUI - it creates everything else it needs on first run.
echo.
exit /b 0

:error
echo.
echo Build failed. See the error above.
exit /b 1
