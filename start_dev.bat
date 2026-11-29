@echo off
title Khoi Dong Toan Bo He Thong - MeoPhim Factory
echo =======================================================
echo          KHOI DONG MEOPHIM (SERVER + CLIENT)
echo =======================================================
echo.

echo 0. Giai phong port 3000 va 8000 neu dang bi chiem dung...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr /R ":3000[ \t]" ^| findstr LISTENING') do taskkill /f /pid %%a >nul 2>&1
for /f "tokens=5" %%a in ('netstat -aon ^| findstr /R ":8000[ \t]" ^| findstr LISTENING') do taskkill /f /pid %%a >nul 2>&1
timeout /t 1 /nobreak >nul

echo Dang khoi dong Backend Django (Port 8000)...
start "Backend Django" cmd /k "cd /d "%~dp0server" && set DEBUG=True && set SECURE_SSL_REDIRECT=False && .\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000"

echo Dang khoi dong Frontend Next.js (Port 3000)...
start "Frontend Next.js" cmd /k "cd /d "%~dp0client" && npm run dev"

echo.
echo =======================================================
echo  - Frontend:     http://localhost:3000
echo  - Phim Hay OTT: http://localhost:3000/phimhay
echo  - Backend:      http://127.0.0.1:8000
echo =======================================================
echo Da khoi dong 2 cua so rieng biet.
pause
