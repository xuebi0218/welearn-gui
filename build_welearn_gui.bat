@echo off
chcp 65001 >nul
echo ==========================================
echo   WelearnGUI - 打包（版本号自动带出）
echo ==========================================
echo.
echo 版本号取自 src\welearn_gui.py 的 APP_VERSION，
echo 产物：dist\WelearnGUI-vX.Y.exe
echo.

cd /d "%~dp0"
python tools\build.py %*

if errorlevel 1 (
    echo.
    echo [失败] 打包出错，请查看上面的输出。
    pause
    exit /b 1
)

echo.
echo ==========================================
echo  打包完成，产物在 dist\ 目录：
dir /b dist\WelearnGUI-v*.exe
echo ==========================================
pause
