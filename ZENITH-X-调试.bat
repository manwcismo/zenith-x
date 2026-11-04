@echo off
chcp 65001 >nul
title ZENITH-X (debug console)
cd /d "%~dp0app"
"C:\Users\adong\miniconda3\python.exe" "%~dp0app\ZenithX.py"
if errorlevel 1 pause
