# stop.ps1 - SuperBizAgent stopper (PowerShell)
# Usage: .\stop.ps1   (or powershell -ExecutionPolicy Bypass -File stop.ps1)

$ErrorActionPreference = "Continue"
# 定位到项目根目录（脚本位于 scripts/，上一级即项目根），保证 vector-database.yml 路径正确
Set-Location (Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Definition))

function Step($msg) { Write-Host ""; Write-Host "==== $msg ====" -ForegroundColor Cyan }
function Ok($msg)   { Write-Host "  [OK]   $msg" -ForegroundColor Green }
function Info($msg) { Write-Host "  [INFO] $msg" -ForegroundColor Gray }

$filters = @(
    "%uvicorn app.main:app%",
    "%cls_server.py%",
    "%monitor_server.py%"
)

Step "Stopping SuperBizAgent processes"
$killed = 0
foreach ($f in $filters) {
    $procs = Get-CimInstance Win32_Process -Filter "CommandLine LIKE '$f'" -ErrorAction SilentlyContinue
    foreach ($p in $procs) {
        try {
            Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop
            $killed++
            Info "Stopped PID $($p.ProcessId): $($p.CommandLine)"
        } catch {
            Write-Host "  [ERR]  Could not stop PID $($p.ProcessId): $($_.Exception.Message)" -ForegroundColor Red
        }
    }
}
if ($killed -eq 0) { Info "No related processes running" } else { Ok "Stopped $killed process(es)" }

Step "Stopping Milvus containers"
$m = docker ps --format "{{.Names}}" 2>$null | Select-String "milvus"
if ($m) {
    docker compose -f vector-database.yml down
    if ($LASTEXITCODE -eq 0) { Ok "Milvus containers stopped" } else { Write-Host "  [ERR]  Docker stop failed" -ForegroundColor Red }
} else {
    Info "Milvus containers not running"
}

Write-Host ""
Write-Host "========================================" -ForegroundColor Green
Write-Host " All services stopped" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Green
Write-Host " To also clean Docker volumes, run:" -ForegroundColor Gray
Write-Host "   docker compose -f vector-database.yml down -v" -ForegroundColor Gray
