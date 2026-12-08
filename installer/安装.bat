@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem The installer itself is a Python program, so it needs an interpreter to start.
rem This used to hardcode one person's conda path. Keep the ASCII parts ASCII-only:
rem cmd parses .bat in the OEM codepage.
setlocal enabledelayedexpansion

set "PYEXE="
if exist "%~dp0..\python\python.exe" set "PYEXE=%~dp0..\python\python.exe"
if not defined PYEXE (
  for /f "delims=" %%i in ('where python.exe 2^>nul') do (
    if not defined PYEXE set "PYEXE=%%i"
  )
)
if not defined PYEXE (
  for /f "delims=" %%i in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do (
    if not defined PYEXE set "PYEXE=%%i"
  )
)
if not defined PYEXE (
  for %%p in (
    "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
    "%ProgramFiles%\Python313\python.exe"
    "%ProgramFiles%\Python312\python.exe"
    "%ProgramFiles%\Python311\python.exe"
    "%ProgramFiles%\Python310\python.exe"
  ) do (
    if not defined PYEXE if exist "%%~p" set "PYEXE=%%~p"
  )
)
if not defined PYEXE (
  echo.
  echo   [!] Python not found. Install Python 3.10+ and tick "Add python.exe to PATH".
  echo.
  pause
  exit /b 1
)

"%PYEXE%" "install.py"
echo.
pause
