param(
    [ValidateSet("backend", "frontend", "both", "test", "install")]
    [string]$Target = "both"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot

function Start-Backend {
    Write-Host "==> 启动后端 http://127.0.0.1:8081 (docs: /docs)" -ForegroundColor Cyan
    Push-Location (Join-Path $Root "backend")
    try {
        uv run uvicorn app.main:app --reload --port 8081
    }
    finally { Pop-Location }
}

function Start-Frontend {
    Write-Host "==> 启动前端 http://127.0.0.1:5175" -ForegroundColor Cyan
    Push-Location (Join-Path $Root "frontend")
    try {
        npm run dev
    }
    finally { Pop-Location }
}

function Install-All {
    Write-Host "==> 安装后端依赖 (uv sync)" -ForegroundColor Cyan
    Push-Location (Join-Path $Root "backend"); uv sync --extra dev; Pop-Location
    Write-Host "==> 安装前端依赖 (npm install)" -ForegroundColor Cyan
    Push-Location (Join-Path $Root "frontend"); npm install; Pop-Location
}

function Run-Tests {
    Write-Host "==> 后端测试" -ForegroundColor Cyan
    Push-Location (Join-Path $Root "backend")
    uv run pytest -q
    uv run ruff check .
    Pop-Location
    Write-Host "==> 前端类型检查" -ForegroundColor Cyan
    Push-Location (Join-Path $Root "frontend")
    npm run typecheck
    Pop-Location
}

switch ($Target) {
    "backend"  { Start-Backend }
    "frontend" { Start-Frontend }
    "install"  { Install-All }
    "test"     { Run-Tests }
    "both" {
        Start-Process -FilePath "powershell" -ArgumentList "-NoExit", "-Command", "& '$PSCommandPath' -Target frontend"
        Start-Backend
    }
}
