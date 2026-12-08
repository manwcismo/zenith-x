@echo off
chcp 65001 >nul
title ZENITH-X (debug console)
rem Debug launcher: keeps the console so tracebacks stay visible.
rem Interpreter discovery is identical to ZENITH-X.bat.
rem Keep the ASCII parts ASCII-only: cmd parses .bat in the OEM codepage.
setlocal enabledelayedexpansion
cd /d "%~dp0app"

set "PYEXE="
if exist "%~dp0python\python.exe" set "PYEXE=%~dp0python\python.exe"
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
  echo   [!] Python not found. Install Python 3.10+ or put it at "%~dp0python\python.exe".
  echo.
  pause
  exit /b 1
)

"%PYEXE%" "%~dp0app\ZenithX.py"
if errorlevel 1 pause
