@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================
echo   安装扫描件 OCR 组件（约 100MB）
echo ============================================
echo.
echo 用于识别"图片型 PDF"（扫描件、拍照件）里的文字。
echo 不装也能用：其他格式不受影响，扫描件会提示需要 OCR。
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [提示] 还没建好环境，请先双击 启动.bat 跑一次。
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m pip install -r requirements-ocr.txt -i https://mirrors.aliyun.com/pypi/simple/ --trusted-host mirrors.aliyun.com
if errorlevel 1 (
    echo.
    echo [失败] OCR 组件安装失败，多为网络问题，可重试。
    pause
    exit /b 1
)

echo.
echo [完成] OCR 组件已安装。重新双击 启动.bat 即可识别扫描件。
pause
