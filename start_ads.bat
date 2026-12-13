@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
echo ============================================
echo   汽水音乐 自动领VIP
echo ============================================
echo.
echo 启动看护程序：自动挑在线设备（USB/无线），掉线自动重连
echo 停止：关掉本窗口或双击 stop_ads.bat
echo.
python3 supervisor.py
echo.
echo 已退出。日志：run_live.txt / supervisor.log
pause
