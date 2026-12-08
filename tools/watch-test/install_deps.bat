@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Ставлю зависимости (numpy, Pillow, opencv-python)...
python -m pip install --upgrade numpy Pillow opencv-python
echo.
echo Готово. Теперь перетащите видео на encode_and_preview.bat
pause
