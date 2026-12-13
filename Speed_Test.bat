@echo off
title PC Cleaner - Speed Test
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo.
    echo ============================================
    echo   Python was not found. Please install it first:
    echo   https://www.python.org/downloads/
    echo   Tick "Add python.exe to PATH" while installing.
    echo ============================================
    echo.
    pause
    exit /b 1
)

echo.
echo Speed test starting. It makes its own temporary test files in your
echo Temp folder and deletes only those. It takes a few minutes.
echo Please do not use the PC heavily until it finishes.
echo.
python "%~dp0speed_test.py" %*
echo.
echo Done. Please send the file  speed_test_result.txt  from this folder.
pause
