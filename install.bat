@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ==========================================
echo   Установка MouseHub...
echo ==========================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [ОШИБКА] Python не найден!
    echo Установи Python 3.10+ с https://www.python.org/downloads/ (поставь галочку "Add Python to PATH").
    pause
    exit /b 1
)

if not exist ".venv" (
    echo [1/2] Создаю виртуальное окружение .venv...
    python -m venv .venv
    if errorlevel 1 (
        echo [ОШИБКА] Не удалось создать .venv
        pause
        exit /b 1
    )
)

echo [2/2] Устанавливаю зависимости...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ОШИБКА] Не удалось установить зависимости.
    pause
    exit /b 1
)

echo.
echo ==========================================
echo   Готово! Запускай MouseHub.bat
echo ==========================================
pause
