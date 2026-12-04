# 一键启动：双击或在本目录执行  .\start.ps1
param([int]$Port = 8765)
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Push-Location (Join-Path $root "backend")
try {
    Write-Host "MindTrace-Agent 启动中：http://127.0.0.1:$Port" -ForegroundColor Green
    python -m mindtrace.server --port $Port --data-dir (Join-Path $root "data")
} finally {
    Pop-Location
}
