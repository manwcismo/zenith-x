@echo off
title Start Local Model (llama.cpp :8080)
powershell -NoProfile -ExecutionPolicy Bypass -File "C:\zenith\tools\ask-zx.ps1" -EnsureOnly
if errorlevel 1 (
  echo.
  echo Failed. See C:\zenith\app\zx_data\ondemand_server.err.log
  pause
) else (
  timeout /t 2 >nul
)
