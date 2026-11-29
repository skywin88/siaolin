@echo off
title Auto-Sync KKPhim Daemon - MeoPhim
echo =======================================================
echo     AUTO-SYNC KKPHIM (PHIMAPI.COM) - MEOPHIM
echo =======================================================
echo He thong se tu dong cap nhat phim va tap moi moi 30 phut.
echo Nhan Ctrl + C de dung.
echo.

cd /d "%~dp0server"
if not exist ".\.venv\Scripts\python.exe" (
    echo [ERROR] Khong tim thay Python virtualenv tai "%~dp0server\.venv\Scripts\python.exe"
    echo Vui long tao .venv va cai dat requirements.txt truoc khi chay.
    pause
    exit /b 1
)
.\.venv\Scripts\python.exe manage.py auto_sync_kkphim --interval 30 --pages 2
pause
