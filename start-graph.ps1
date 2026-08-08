# start-graph.ps1 - 运维知识图谱可视化独立页面启动器
# 在 9901 端口启动 static 目录的静态服务，并自动打开图谱页面
# 用法: .\start-graph.ps1  （若被策略拦截: powershell -ExecutionPolicy Bypass -File start-graph.ps1）

$ErrorActionPreference = "Continue"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $ProjectRoot

$Port = 9901
$Url = "http://127.0.0.1:$Port/graph.html"

Write-Host "====================================" -ForegroundColor Cyan
Write-Host " 运维知识图谱可视化 - 独立页面" -ForegroundColor Cyan
Write-Host "====================================" -ForegroundColor Cyan
Write-Host ""

# 优先项目虚拟环境 Python
$PyCmd = "python"
if (Test-Path ".\.venv\Scripts\python.exe") {
    $PyCmd = ".\.venv\Scripts\python.exe"
}

# 检查端口占用
$inUse = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($inUse) {
    Write-Host "[提示] 端口 $Port 已被占用，服务可能已在运行。" -ForegroundColor Yellow
    Write-Host "直接打开: $Url" -ForegroundColor Green
    Start-Process $Url
    exit 0
}

Write-Host "[信息] 使用 $PyCmd 启动静态服务，端口 $Port" -ForegroundColor Gray
Write-Host "[信息] 服务目录: $ProjectRoot\static" -ForegroundColor Gray
Write-Host "[提示] 请确保后端服务已启动（start.bat / make start，端口 9900）" -ForegroundColor Yellow
Write-Host ""

# 后台启动 http.server
Start-Process -FilePath $PyCmd -ArgumentList "-m","http.server","$Port","--directory","$ProjectRoot\static" -WindowStyle Minimized

# 等待服务就绪后打开浏览器
Start-Sleep -Seconds 1
Start-Process $Url

Write-Host ""
Write-Host "====================================" -ForegroundColor Green
Write-Host "已在浏览器打开: $Url" -ForegroundColor Green
Write-Host "图谱数据来自后端: http://127.0.0.1:9900/demo/graph" -ForegroundColor Gray
Write-Host "如需停止服务，请关闭后台的 python(http.server) 进程" -ForegroundColor Gray
Write-Host "====================================" -ForegroundColor Green
