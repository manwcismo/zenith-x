@echo off
chcp 65001 >nul
title ZENITH-X - switch model profile
rem Locate everything relative to this file; no hardcoded C:\zenith or conda path.
rem Keep the ASCII parts ASCII-only: cmd parses .bat in the OEM codepage.
setlocal enabledelayedexpansion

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
  echo [!] Python not found. Install Python 3.10+ or put it at "%~dp0python\python.exe".
  pause
  exit /b 1
)

"%PYEXE%" "%~dp0app\切换模型配置.py"
echo.
pause
