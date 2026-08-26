# start.ps1 - SuperBizAgent one-click launcher (PowerShell)
# Usage:
#   .\start.ps1                 normal start
#   .\start.ps1 -SkipDocker     skip Docker (Milvus already running)
#   .\start.ps1 -SkipUpload     start without uploading docs
# If blocked by policy, run:  powershell -ExecutionPolicy Bypass -File start.ps1

[CmdletBinding()]
param(
    [switch]$SkipDocker,
    [switch]$SkipUpload
)

$ErrorActionPreference = "Continue"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $ProjectRoot

# Use 127.0.0.1 (IPv4) explicitly: the server binds 0.0.0.0:9900 only, and
# PowerShell's Invoke-WebRequest resolves "localhost" to IPv6 (::1) first,
# which would fail to connect. 127.0.0.1 avoids that ambiguity.
$VenvPython = ".\.venv\Scripts\python.exe"
$SERVER_URL = "http://127.0.0.1:9900"

function Step($msg) { Write-Host ""; Write-Host "==== $msg ====" -ForegroundColor Cyan }
function Ok($msg)   { Write-Host "  [OK]   $msg" -ForegroundColor Green }
function Warn($msg) { Write-Host "  [WARN] $msg" -ForegroundColor Yellow }
function Err($msg)  { Write-Host "  [ERR]  $msg" -ForegroundColor Red }
function Info($msg) { Write-Host "  [INFO] $msg" -ForegroundColor Gray }

Step "Cleaning up any stale service processes"
$svcFilters = @('%uvicorn app.main:app%', '%cls_server.py%', '%monitor_server.py%')
foreach ($sf in $svcFilters) {
    Get-CimInstance Win32_Process -Filter "CommandLine LIKE '$sf'" -ErrorAction SilentlyContinue | ForEach-Object {
        try {
            Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop
            Info ("Killed stale PID " + $_.ProcessId)
        } catch { }
    }
}
Start-Sleep -Seconds 1

Step "[1/5] Checking virtual environment"
if (-not (Test-Path $VenvPython)) {
    if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
        Err "python not found. Install Python 3.11+ and add it to PATH."
        exit 1
    }
    Info "No .venv found, creating one..."
    python -m venv .venv
    & $VenvPython -m pip install --upgrade pip -q
    & $VenvPython -m pip install -e . -q
    Ok "Virtual environment created and dependencies installed"
} else {
    Ok "Virtual environment exists (.venv)"
}

Step "[2/5] Milvus vector database"
if ($SkipDocker) {
    Info "SkipDocker set, skipping Docker check"
} else {
    $running = docker ps --format "{{.Names}}" 2>$null | Select-String "milvus-standalone"
    if (-not $running) {
        Info "Starting Milvus via docker compose..."
        docker compose -f vector-database.yml up -d
        if ($LASTEXITCODE -ne 0) {
            Err "Docker start failed. Make sure Docker Desktop is running."
            exit 1
        }
    } else {
        Ok "Milvus container already running"
    }

    # Wait until Milvus is actually healthy (standalone takes ~1-2 min to be ready)
    Info "Waiting for Milvus to become healthy (up to 180s)..."
    $milvusReady = $false
    for ($j = 0; $j -lt 180; $j++) {
        $st = docker inspect -f "{{.State.Health.Status}}" milvus-standalone 2>$null
        if ($st -eq "healthy") { $milvusReady = $true; break }
        Start-Sleep -Seconds 1
    }
    if (-not $milvusReady) {
        Err "Milvus did not become healthy within 180s. Check: docker logs milvus-standalone"
        exit 1
    }
    Ok "Milvus is healthy"
}

Step "[3/5] Starting CLS MCP server"
Start-Process -FilePath $VenvPython -ArgumentList "mcp_servers/cls_server.py" -WindowStyle Hidden -RedirectStandardOutput "logs\mcp_cls.log" -RedirectStandardError "logs\mcp_cls.err"
Start-Sleep -Seconds 2
Ok "CLS MCP started"

Step "[4/5] Starting Monitor MCP server"
Start-Process -FilePath $VenvPython -ArgumentList "mcp_servers/monitor_server.py" -WindowStyle Hidden -RedirectStandardOutput "logs\mcp_monitor.log" -RedirectStandardError "logs\mcp_monitor.err"
Start-Sleep -Seconds 2
Ok "Monitor MCP started"

Step "[5/5] Starting FastAPI server"
Start-Process -FilePath $VenvPython -ArgumentList "-m","uvicorn","app.main:app","--host","0.0.0.0","--port","9900" -WindowStyle Hidden -RedirectStandardOutput "logs\fastapi_console.log" -RedirectStandardError "logs\fastapi_console.err"
Info "Waiting for FastAPI + Milvus health (up to 120s)..."

$ready = $false
for ($i = 0; $i -lt 120; $i++) {
    try {
        $r = Invoke-WebRequest -Uri "$SERVER_URL/health" -UseBasicParsing -TimeoutSec 2
        if ($r.StatusCode -eq 200) { $ready = $true; break }
    } catch { }
    Start-Sleep -Seconds 1
}
if (-not $ready) {
    Err "FastAPI not ready within 120s. Check logs\fastapi_console.log / logs\app_*.log"
    exit 1
}
Ok "FastAPI is up: $SERVER_URL"

if (-not $SkipUpload) {
    Step "Uploading docs to vector database"
    $docs = Get-ChildItem "aiops-docs\*.md" -ErrorAction SilentlyContinue
    if ($docs.Count -eq 0) {
        Warn "No .md files in aiops-docs, skipping upload"
    } else {
        # 查询已入库来源，跳过已入库的文件（避免每次启动重复切分上传）
        $indexed = @{}
        try {
            $resp = Invoke-RestMethod -Uri "$SERVER_URL/api/indexed_sources" -Method Get -TimeoutSec 15
            if ($resp.code -eq 200 -and $resp.data -and $resp.data.sources) {
                foreach ($s in $resp.data.sources) { $indexed[$s] = $true }
                Info "Already indexed $($resp.data.count) files, skip those"
            }
        } catch {
            Warn "Failed to query indexed sources: $($_.Exception.Message), will upload all"
        }

        $uploaded = 0
        $skipped = 0
        foreach ($f in $docs) {
            if ($indexed.ContainsKey($f.Name)) {
                Info "Skip (already indexed): $($f.Name)"
                $skipped++
                continue
            }
            Info "Uploading: $($f.Name)"
            $out = & curl.exe -s -m 120 -X POST "$SERVER_URL/api/upload" -F "file=@$($f.FullName)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $out -match '"code":\s*200') {
                Ok "Uploaded: $($f.Name)"
                $uploaded++
            } else {
                Err "Upload failed: $($f.Name)"
            }
        }
        Ok "Docs uploaded (uploaded=$uploaded, skipped=$skipped)"
    }
} else {
    Info "SkipUpload set, skipping doc upload"
}

Write-Host ""
Write-Host "========================================" -ForegroundColor Green
Write-Host " All services started!" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Green
Write-Host " Web UI  : $SERVER_URL"
Write-Host " API Docs: $SERVER_URL/docs"
Write-Host " Stop    : .\stop.ps1"
Write-Host ""
Write-Host " Logs:" -ForegroundColor Gray
Write-Host "   FastAPI : logs\app_*.log (Loguru)" -ForegroundColor Gray
Write-Host "   CLS MCP : type logs\mcp_cls.log" -ForegroundColor Gray
Write-Host "   Monitor : type logs\mcp_monitor.log" -ForegroundColor Gray
