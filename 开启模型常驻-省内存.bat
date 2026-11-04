@echo off
chcp 65001 >nul
title 千问助手 - 开启模型常驻（省内存模式 · 空闲30分钟自动卸载）
powershell -NoProfile -ExecutionPolicy Bypass -File "C:\zenith\安装开机自启.ps1" -IdleMinutes 30
echo.
pause
