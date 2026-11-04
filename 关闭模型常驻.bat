@echo off
chcp 65001 >nul
title 千问助手 - 关闭模型常驻
powershell -NoProfile -ExecutionPolicy Bypass -File "C:\zenith\安装开机自启.ps1" -Uninstall
echo.
pause
