@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

REM 跳转到项目根目录（脚本位于 scripts/，上一级即项目根），保证 %cd% 和相对路径正确
cd /d "%~dp0.."

echo ====================================
echo  运维知识图谱可视化 - 独立页面
echo ====================================
echo.

REM 优先使用项目虚拟环境的 Python，其次系统 Python
set PYTHON_CMD=python
if exist .venv\Scripts\python.exe (
    set PYTHON_CMD=.venv\Scripts\python.exe
)

set PORT=9901
set URL=http://127.0.0.1:%PORT%/graph.html

REM 检查端口是否已被占用（只匹配 LISTENING 状态，忽略 TIME_WAIT 残留连接）
netstat -ano | findstr ":%PORT% " | findstr "LISTENING" >nul 2>&1
if not errorlevel 1 (
    echo [提示] 端口 %PORT% 已被占用，可能服务已在运行。
    echo 直接打开: %URL%
    start "" "%URL%"
    goto :eof
)

echo [信息] 使用 %PYTHON_CMD% 启动静态服务，端口 %PORT%
echo [信息] 服务目录: %cd%\static
echo [提示] 请确保后端服务已启动（运行 start.bat 或 make start，端口 9900）
echo.

REM 启动静态服务器（新窗口，避免占用本窗口）
start "Graph Visualizer" %PYTHON_CMD% -m http.server %PORT% --directory "%cd%\static"

REM 等待服务就绪后打开浏览器
timeout /t 1 /nobreak >nul
start "" "%URL%"

echo.
echo ====================================
echo  已在浏览器打开: %URL%
echo  图谱数据来自后端: http://127.0.0.1:9900/demo/graph
echo  关闭此窗口不会停止服务，如需停止请关闭
echo  弹出的 "Graph Visualizer" 窗口
echo ====================================
endlocal
