@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not "%~1"=="" goto run_arg

echo Перетащите файл видео на этот .bat — или вставьте путь к видео ниже.
echo Пример: C:\Videos\episode1.mp4
set /p INPUT=Путь к видео (или .zvd для превью): 
if "%INPUT%"=="" goto end
python watch_test.py "%INPUT%"
goto end

:run_arg
python watch_test.py "%~1" %2 %3 %4 %5 %6 %7 %8 %9

:end
echo.
pause
