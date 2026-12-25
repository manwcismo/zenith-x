@echo off
rem ZENITH-X launcher (no console window)
rem
rem This file used to hardcode C:\Users\owner\miniconda3\pythonw.exe, so on any
rem other machine the shortcut silently did nothing (pythonw shows no error).
rem Now the interpreter is discovered in order; if none is found we say so.
rem Keep this file ASCII-only: cmd.exe parses .bat in the OEM codepage, and
rem non-ASCII text here breaks parsing before chcp can take effect.
setlocal enabledelayedexpansion
cd /d "%~dp0app"

set "PYEXE="

rem 1) bundled portable python: <root>\python\python.exe
if exist "%~dp0python\python.exe" set "PYEXE=%~dp0python\python.exe"

rem 2) python on PATH
if not defined PYEXE (
  for /f "delims=" %%i in ('where python.exe 2^>nul') do (
    if not defined PYEXE set "PYEXE=%%i"
  )
)

rem 3) py launcher (installed by the official Windows installer)
if not defined PYEXE (
  for /f "delims=" %%i in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do (
    if not defined PYEXE set "PYEXE=%%i"
  )
)

rem 4) common install locations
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
  echo   [!] Python not found.
  echo.
  echo   Install Python 3.10+ and tick "Add python.exe to PATH",
  echo   or put a portable copy at "%~dp0python\python.exe".
  echo.
  pause
  exit /b 1
)

rem prefer pythonw.exe so no console window is left behind
set "PYW=%PYEXE:python.exe=pythonw.exe%"
if not exist "%PYW%" set "PYW=%PYEXE%"

start "" "%PYW%" "%~dp0app\ZenithX.py"
