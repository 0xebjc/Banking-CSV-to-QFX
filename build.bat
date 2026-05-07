@echo off
REM One-command build for the Windows portable .exe.
REM
REM Run this once after cloning the repo on a Windows machine that has
REM Python 3.9+ installed. Output: dist\BankingCSVtoQFX.exe — a single
REM ~20 MB self-contained executable that needs no Python on whatever
REM machine you copy it to (e.g., the thumb drive you hand off).
REM
REM   1. git clone <repo>
REM   2. cd Banking-CSV-to-QFX
REM   3. build.bat
REM   4. Copy dist\BankingCSVtoQFX.exe + accounts.ini + the working dirs
REM      onto a thumb drive. Done.

setlocal

REM Always run relative to the script's own directory.
cd /d "%~dp0"

echo Bootstrapping pip (no-op if already installed)...
python -m ensurepip --default-pip 2>nul

echo Installing build dependencies (offline, from .\wheels\)...
python -m pip install ^
    --no-index ^
    --find-links wheels ^
    -r requirements-dev.txt ^
    || goto :error

echo.
echo Cleaning prior builds...
if exist build rmdir /s /q build
if exist dist  rmdir /s /q dist

echo.
echo Building BankingCSVtoQFX.exe...
python -m PyInstaller BankingCSVtoQFX.spec || goto :error

echo.
echo =========================================================
echo  Build complete: dist\BankingCSVtoQFX.exe
echo =========================================================
echo.
echo  Copy dist\BankingCSVtoQFX.exe alongside your accounts.ini,
echo  downloaded\, csv_sources\, and qfx_converted_output\ onto
echo  a thumb drive. Double-click the .exe to launch the GUI.
echo.
exit /b 0

:error
echo.
echo Build failed. See the error above.
exit /b 1
