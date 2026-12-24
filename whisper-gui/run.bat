@echo off
echo.
echo ========================================
echo   Whisper GUI - Starting...
echo ========================================
echo.

if not exist "whisper_gui.py" (
    echo [ERROR] whisper_gui.py not found!
    echo Make sure you run this bat from the whisper_gui folder
    pause
    exit /b 1
)

python -c "import faster_whisper" >nul 2>&1
if errorlevel 1 (
    echo [WARNING] faster-whisper not installed.
    echo Run install.bat first!
    echo.
    pause
    exit /b 1
)

echo Launching Whisper GUI...
echo.
python whisper_gui.py

if errorlevel 1 (
    echo.
    echo [ERROR] Program crashed.
    echo Make sure all dependencies are installed (install.bat)
    pause
)
