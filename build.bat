@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   汽水音乐自动领VIP 打包
echo ============================================
echo.
python -m PyInstaller --noconfirm --onefile --console --name qishui_worker --distpath dist --workpath build qishui_adb.py
if errorlevel 1 goto fail
python -m PyInstaller --noconfirm --onefile --windowed --name 汽水音乐自动领VIP --distpath dist --workpath build gui.py
if errorlevel 1 goto fail
echo.
if not exist "dist\adb.exe" (
    echo [提示] dist 里没有 adb.exe，请把 platform-tools 或 scrcpy 里的 adb.exe 复制进去
)
echo.
echo 打包完成，产物在 dist 文件夹
pause
exit /b 0
:fail
echo.
echo 打包失败，看上面报错
pause
exit /b 1
