@echo off
title Khoi Dong Production Test (An Source Map _N_E)
echo =======================================================
echo    BUILD VA CHAY PRODUCTION TREN MAY (AN SOURCE MAP)
echo =======================================================
echo.

echo 0. Giai phong port 3000 va 8000 neu dang bi chiem dung...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr /R ":3000[ \t]" ^| findstr LISTENING') do taskkill /f /pid %%a >nul 2>&1
for /f "tokens=5" %%a in ('netstat -aon ^| findstr /R ":8000[ \t]" ^| findstr LISTENING') do taskkill /f /pid %%a >nul 2>&1
timeout /t 1 /nobreak >nul

echo 1. Khoi dong Backend Django truoc (Port 8000)...
start "Backend Django" cmd /k "cd /d "%~dp0server" && set SECURE_SSL_REDIRECT=False && .\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000"

echo Doi 3 giay de Backend Django san sang...
timeout /t 3 /nobreak >nul

echo 2. Dang build Next.js Production (khong tao SourceMap)...
cd /d "%~dp0client"
if exist .next rmdir /s /q .next
set INTERNAL_API_URL=http://127.0.0.1:8000
set BACKEND_URL=http://127.0.0.1:8000
set NODE_ENV=production
call npm run build
if errorlevel 1 (
    echo.
    echo [ERROR] Next.js production build that bai! Huy khoi dong Frontend.
    pause
    exit /b 1
)

echo.
echo 3. Khoi dong Frontend Next.js Production (Port 3000)...
start "Next.js Prod" cmd /k "cd /d "%~dp0client" && set INTERNAL_API_URL=http://127.0.0.1:8000 && set BACKEND_URL=http://127.0.0.1:8000 && npm run start"

echo.
echo =======================================================
echo  - Frontend Prod: http://localhost:3000 (Trang Gateway dem)
echo  - Phim Hay OTT:  http://localhost:3000/phimhay (Kho phim + Splash)
echo  - Backend:       http://127.0.0.1:8000
echo  - Source code va _N_E da duoc an hoan toan khoi DevTools!
echo =======================================================
pause
