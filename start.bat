@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0backend"

echo ============================================================
echo  AI 策略收益比赛查询助手 - 一键启动
echo ============================================================
echo.

REM ---------- 1. 检查 Python ----------
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] 未检测到可用的 python 命令。
    echo         请安装 Python 3.10+ 并勾选 "Add Python to PATH"，然后重开本窗口。
    pause
    exit /b 1
)
for /f "delims=" %%v in ('python --version 2^>^&1') do echo [INFO] %%v
echo.

REM ---------- 2. 准备 .env ----------
if not exist .env (
    echo [INFO] 未找到 backend\.env，正在从 .env.example 生成...
    copy .env.example .env >nul
    echo [INFO] 已生成 backend\.env。
    echo        请编辑该文件填入 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL 后重新运行 start.bat。
    echo.
    echo         常见配置：
    echo           DeepSeek : LLM_BASE_URL=https://api.deepseek.com  LLM_MODEL=deepseek-chat
    echo           本地 Ollama: LLM_BASE_URL=http://localhost:11434/v1 LLM_MODEL=qwen2.5:7b-instruct
    echo.
    pause
    exit /b 1
)

REM ---------- 3. 安装依赖 ----------
echo [INFO] 安装/校验依赖（首次运行需要几分钟，可加 -i 换国内镜像）...
python -m pip install -r requirements.txt
if errorlevel 1 (
    echo [WARN] 直连安装失败，尝试清华镜像...
    python -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
    if errorlevel 1 (
        echo [ERROR] 依赖安装失败，请检查网络或 Python 环境。
        pause
        exit /b 1
    )
)
echo.

REM ---------- 4. 启动服务 ----------
if "%SERVER_PORT%"=="" set SERVER_PORT=8000
echo [INFO] 启动服务：http://localhost:%SERVER_PORT%/
echo [INFO] 健康检查：http://localhost:%SERVER_PORT%/api/health
echo [INFO] 按 Ctrl+C 停止
echo.
python -m uvicorn main:app --host 0.0.0.0 --port %SERVER_PORT% --log-config log_config.json
pause
