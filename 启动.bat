@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "URL=http://127.0.0.1:8770"

echo ============================================
echo   DOCVIZ - 本地文档分析工具
echo ============================================
echo.

REM ---------- 1) 已经在跑就直接开浏览器，不重复启动 ----------
netstat -ano | findstr ":8770" | findstr "LISTENING" >nul 2>&1
if not errorlevel 1 (
    echo 服务已在运行，正在打开浏览器...
    start "" %URL%
    timeout /t 2 >nul
    exit /b 0
)

REM ---------- 2) 配置文件（模板里没有密钥） ----------
if not exist "config.json" (
    if exist "config.example.json" (
        copy "config.example.json" "config.json" >nul
        echo [提示] 已创建 config.json。要启用大模型，请用记事本打开
        echo        它并填写 llm.api_key；不填则走纯规则模式。
        echo.
    )
)

REM ---------- 3) 检查 Python 与版本 ----------
where python >nul 2>&1
if errorlevel 1 (
    echo [错误] 未找到 Python。
    echo.
    echo   请先安装 Python 3.10 或更高版本：
    echo   https://www.python.org/downloads/
    echo   安装时务必勾选 "Add Python to PATH"，装完重新双击本文件。
    echo.
    pause
    exit /b 1
)

REM Python 可能"在 PATH 里但跑不起来"（典型是 Microsoft Store 的占位程序），
REM 这种情况和"没装 Python"的修法不同，要分开提示。
python -c "import sys" >nul 2>&1
if errorlevel 1 (
    echo [错误] 找到了 python 命令，但它无法正常运行。
    echo.
    echo   常见原因：装的是 Microsoft Store 的占位程序，或安装已损坏。
    echo   请到 https://www.python.org/downloads/ 重新安装，
    echo   安装时勾选 "Add Python to PATH"，并在"应用执行别名"里
    echo   关掉 python.exe / python3.exe 的商店别名。
    echo.
    pause
    exit /b 1
)

python -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>&1
if errorlevel 1 (
    echo [错误] Python 版本过低，本工具需要 3.10 或更高。
    python --version
    echo.
    echo   请到 https://www.python.org/downloads/ 装新版。
    echo.
    pause
    exit /b 1
)

for /f "tokens=2" %%v in ('python --version 2^>^&1') do set "PYVER=%%v"
echo 检测到 Python %PYVER%

REM ---------- 4) 首次运行：建独立环境 + 装依赖 ----------
if not exist ".venv\Scripts\python.exe" (
    echo [首次运行] 正在创建独立环境（不影响系统 Python）...
    python -m venv .venv
    if errorlevel 1 (
        echo [错误] 创建虚拟环境失败。
        pause
        exit /b 1
    )
    echo [首次运行] 正在安装依赖，约 3-5 分钟，请勿关闭本窗口...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip -q
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/ --trusted-host mirrors.aliyun.com
    if errorlevel 1 (
        echo.
        echo [错误] 依赖安装失败，通常是网络问题。
        echo        可以关掉重试一次；仍然失败请把这个窗口截图发我。
        pause
        exit /b 1
    )
    echo [首次运行] 依赖安装完成。
    echo.
    echo [可选] 扫描件（图片型 PDF）需要 OCR 组件，约 100MB。
    echo        需要的话双击 安装OCR.bat；不装不影响其他格式。
    echo.
)

REM ---------- 5) 延迟 6 秒开浏览器（等服务绑定端口） ----------
start "" /b cmd /c "timeout /t 6 >nul & start %URL%"

echo 正在启动服务：%URL%
echo 关闭本窗口即停止服务。
echo.
".venv\Scripts\python.exe" app.py

pause
