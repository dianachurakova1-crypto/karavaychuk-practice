@echo off
echo.
echo ========================================
echo   Whisper GUI - Install Dependencies
echo ========================================
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python is not installed!
    echo.
    echo Download Python from: https://www.python.org/downloads/
    echo During install, check: Add Python to PATH
    echo.
    pause
    exit /b 1
)

echo [OK] Python found:
python --version
echo.

pip --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] pip not found!
    echo Reinstall Python with "Add Python to PATH" checked
    pause
    exit /b 1
)

echo [OK] pip found
echo.
echo Installing dependencies...
echo.
pip install -r requirements.txt

if errorlevel 1 (
    echo.
    echo [ERROR] Failed to install some packages!
    echo Try: pip install faster-whisper yt-dlp
    pause
    exit /b 1
)

echo.
echo ========================================
echo   Done! All dependencies installed.
echo   To start: run.bat
echo ========================================
echo.
pause
