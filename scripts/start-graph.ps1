# start-graph.ps1 - Ops knowledge graph visualizer launcher (independent page)
# Starts a static server on port 9901 serving the static/ directory, then opens the graph page.
# Usage: .\start-graph.ps1
#   If blocked by policy: powershell -ExecutionPolicy Bypass -File start-graph.ps1

$ErrorActionPreference = "Continue"
# Script lives in scripts/, one level up is the project root, so relative paths resolve correctly.
$ProjectRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Definition)
Set-Location $ProjectRoot

$Port = 9901
$Url = "http://127.0.0.1:$Port/graph.html"

Write-Host "====================================" -ForegroundColor Cyan
Write-Host " Ops Knowledge Graph Visualizer" -ForegroundColor Cyan
Write-Host "====================================" -ForegroundColor Cyan
Write-Host ""

# Prefer project venv python, fall back to system python
$PyCmd = "python"
if (Test-Path ".\.venv\Scripts\python.exe") {
    $PyCmd = ".\.venv\Scripts\python.exe"
}

# Check if port is already in use
$inUse = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($inUse) {
    Write-Host "[INFO] Port $Port already in use, server may already be running." -ForegroundColor Yellow
    Write-Host "Opening: $Url" -ForegroundColor Green
    Start-Process $Url
    exit 0
}

Write-Host "[INFO] Using $PyCmd to start static server on port $Port" -ForegroundColor Gray
Write-Host "[INFO] Serving directory: $ProjectRoot\static" -ForegroundColor Gray
Write-Host "[HINT] Ensure the backend is running (start.bat / make start, port 9900)" -ForegroundColor Yellow
Write-Host ""

# Start http.server in background (minimized window)
Start-Process -FilePath $PyCmd -ArgumentList "-m","http.server","$Port","--directory","$ProjectRoot\static" -WindowStyle Minimized

# Wait a moment then open the browser
Start-Sleep -Seconds 1
Start-Process $Url

Write-Host ""
Write-Host "====================================" -ForegroundColor Green
Write-Host "Opened in browser: $Url" -ForegroundColor Green
Write-Host "Graph data comes from backend: http://127.0.0.1:9900/api/demo/graph" -ForegroundColor Gray
Write-Host "To stop, close the background python(http.server) process." -ForegroundColor Gray
Write-Host "====================================" -ForegroundColor Green
