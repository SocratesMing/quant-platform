<#
.SYNOPSIS
    量化研究平台：前后端一键启停（后台常驻 + 日志 + pid）。

.DESCRIPTION
    与 scripts/dev.ps1 的区别：dev.ps1 把服务挂在当前终端里，关掉终端服务就没了；
    本脚本用 Start-Process 把服务脱离终端拉起，并把 pid 与日志落到 logs/，
    因此关掉终端、重开会话都不影响服务在跑。

    后端走 backend/main.py（读 config.yaml 的 host / port / debug），
    前端走 frontend 的 npm run dev（Vite，端口 5175）。

.EXAMPLE
    ./scripts/serve.ps1                       # 启动前后端；已经在跑就只报告状态
    ./scripts/serve.ps1 status                # 状态（pid / 端口 / HTTP 探活）
    ./scripts/serve.ps1 restart -Target backend
    ./scripts/serve.ps1 stop
    ./scripts/serve.ps1 start -Target backend -Reload   # 后端带热重载启动
#>
param(
    [ValidateSet("start", "stop", "restart", "status")]
    [string]$Action = "start",

    [ValidateSet("both", "backend", "frontend", "worker", "all")]
    [string]$Target = "both",

    # 后端加 --reload：开发时改 Python 代码自动重生效；常驻运行不建议开
    [switch]$Reload
)

$ErrorActionPreference = "Stop"

$Root        = Split-Path -Parent $PSScriptRoot
$LogDir      = Join-Path $Root "logs"
$BackendDir  = Join-Path $Root "backend"
$FrontendDir = Join-Path $Root "frontend"
$Python      = Join-Path $BackendDir ".venv\Scripts\python.exe"

# 与 backend/config.yaml、frontend/vite.config.ts 保持一致
$BackendPort  = 8081
$FrontendPort = 5175
# 后端启动同步默认最多等待 300 秒；预留初始化时间，避免脚本在同步完成前误报未就绪。
$BackendReadyTimeoutSeconds = 330

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Write-Step2([string]$Message) { Write-Host "==> $Message" -ForegroundColor Cyan }
function Write-Ok([string]$Message)    { Write-Host "    $Message" -ForegroundColor Green }
function Write-Warn2([string]$Message) { Write-Host "    $Message" -ForegroundColor Yellow }

# ------------------------------------------------------------------ 基础工具

function Get-PortOwner {
    param([int]$Port)
    $conn = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($conn) { return [int]$conn.OwningProcess }
    return 0
}

function Get-SavedPid {
    param([string]$Name)
    $file = Join-Path $LogDir "$Name.pid"
    if (-not (Test-Path $file)) { return 0 }
    $text = (Get-Content $file -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($text -match '^\d+$') { return [int]$text }
    return 0
}

function Test-PidAlive {
    param([int]$ProcessId)
    if ($ProcessId -le 0) { return $false }
    return [bool](Get-Process -Id $ProcessId -ErrorAction SilentlyContinue)
}

function Stop-ProcessTree {
    param([int]$ProcessId)
    if ($ProcessId -le 0) { return }
    # pid 文件可能是上一次遗留的，先确认进程还在，免得 taskkill 刷一屏报错
    if (-not (Test-PidAlive -ProcessId $ProcessId)) { return }
    # /T 连子进程一起收：npm.cmd -> node、venv 的 python 重定向都靠它
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & taskkill.exe /PID $ProcessId /T /F *> $null
    $ErrorActionPreference = $previous
}

function Test-Http {
    param([string]$Url, [int]$TimeoutSec = 5)
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec $TimeoutSec
        return [int]$response.StatusCode
    } catch {
        return 0
    }
}

function Wait-Http {
    param([string]$Url, [int]$Seconds, [string]$Label)
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        $code = Test-Http -Url $Url -TimeoutSec 5
        if ($code -ge 200 -and $code -lt 400) { return $true }
        Start-Sleep -Milliseconds 700
    }
    Write-Warn2 "$Label 在 $Seconds 秒内没有就绪（可查看 logs 下的日志）"
    return $false
}

function Reset-Log {
    param([string]$Path)
    if (Test-Path $Path) { Remove-Item $Path -Force -ErrorAction SilentlyContinue }
}

# ------------------------------------------------------------------ 启动

function Start-Backend {
    Write-Step2 "启动后端 http://127.0.0.1:$BackendPort"
    if (-not (Test-Path $Python)) {
        throw "找不到后端解释器：$Python`n请先执行：cd backend; uv sync"
    }

    $out = Join-Path $LogDir "backend.out.log"
    $err = Join-Path $LogDir "backend.err.log"
    Reset-Log $out
    Reset-Log $err

    if ($Reload) {
        $argumentList = @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "$BackendPort", "--reload")
    } else {
        # main.py 读 config.yaml 的 host / port / debug，与手动启动完全一致；
        # 不用 uv run，避免它在服务运行时去动 .venv
        $argumentList = @("main.py")
    }

    $proc = Start-Process -FilePath $Python -ArgumentList $argumentList `
        -WorkingDirectory $BackendDir -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $out -RedirectStandardError $err

    Set-Content -Path (Join-Path $LogDir "backend.pid") -Value $proc.Id -Encoding ascii
    Write-Ok "pid=$($proc.Id)  日志 logs\backend.out.log / backend.err.log"

    if (Wait-Http -Url "http://127.0.0.1:$BackendPort/api/v1/system/info" -Seconds $BackendReadyTimeoutSeconds -Label "后端") {
        Write-Ok "就绪：/api/v1/system/info 200（监听 pid=$(Get-PortOwner -Port $BackendPort)）"
    }
}

function Start-Frontend {
    Write-Step2 "启动前端 http://127.0.0.1:$FrontendPort"
    $npm = (Get-Command npm.cmd -ErrorAction SilentlyContinue).Source
    if (-not $npm) { $npm = (Get-Command npm -ErrorAction SilentlyContinue).Source }
    if (-not $npm) { throw "找不到 npm，请确认 Node.js 已安装并在 PATH 中" }
    if (-not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
        throw "前端依赖未安装，请先执行：cd frontend; npm install"
    }

    $out = Join-Path $LogDir "frontend.out.log"
    $err = Join-Path $LogDir "frontend.err.log"
    Reset-Log $out
    Reset-Log $err

    $proc = Start-Process -FilePath $npm -ArgumentList @("run", "dev") `
        -WorkingDirectory $FrontendDir -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $out -RedirectStandardError $err

    Set-Content -Path (Join-Path $LogDir "frontend.pid") -Value $proc.Id -Encoding ascii
    Write-Ok "pid=$($proc.Id)  日志 logs\frontend.out.log / frontend.err.log"

    if (Wait-Http -Url "http://127.0.0.1:$FrontendPort/" -Seconds 90 -Label "前端") {
        Write-Ok "就绪：首页 200（监听 pid=$(Get-PortOwner -Port $FrontendPort)）"
    }
}

# ------------------------------------------------------------------ 停止

function Stop-One {
    param([string]$Name, [int]$Port)

    $saved  = Get-SavedPid -Name $Name
    $owner  = Get-PortOwner -Port $Port
    $candidates = @($saved, $owner) | Where-Object { $_ -gt 0 } | Select-Object -Unique
    $targets = @($candidates | Where-Object { Test-PidAlive -ProcessId $_ })

    if (-not $targets) {
        if ($candidates) {
            Write-Ok "$Name 未在运行（logs\$Name.pid 是上次遗留的记录）"
        } else {
            Write-Ok "$Name 未在运行（端口 $Port 空闲）"
        }
        Remove-Item (Join-Path $LogDir "$Name.pid") -Force -ErrorAction SilentlyContinue
        return
    }

    foreach ($procId in $targets) {
        Write-Ok "停止 $Name pid=$procId"
        Stop-ProcessTree -ProcessId $procId
    }
    Start-Sleep -Milliseconds 800

    # 兜底：进程树没收干净时按端口再确认一次
    $still = Get-PortOwner -Port $Port
    if ($still -gt 0) {
        Write-Warn2 "端口 $Port 仍被 pid=$still 占用，再收一次"
        Stop-ProcessTree -ProcessId $still
        Start-Sleep -Milliseconds 800
    }

    if ((Get-PortOwner -Port $Port) -eq 0) {
        Write-Ok "$Name 已停止"
    } else {
        Write-Warn2 "$Name 可能仍在运行，请手动检查端口 $Port"
    }
    Remove-Item (Join-Path $LogDir "$Name.pid") -Force -ErrorAction SilentlyContinue
}

# ------------------------------------------------------------------ 状态

function Show-One {
    param([string]$Name, [int]$Port, [string]$Url)

    $saved = Get-SavedPid -Name $Name
    $owner = Get-PortOwner -Port $Port
    $code  = Test-Http -Url $Url -TimeoutSec 5

    if ($code -ge 200 -and $code -lt 400) { $state = "运行中" }
    elseif ($owner -gt 0)                 { $state = "端口被占用但探活失败" }
    else                                  { $state = "未运行" }

    $savedText = if ($saved -gt 0) { "$saved" } else { "-" }
    $ownerText = if ($owner -gt 0) { "$owner" } else { "-" }
    $codeText  = if ($code -gt 0) { "$code" } else { "--" }

    Write-Host ("  {0,-8} {1,-20} pid(记录)={2,-7} pid(端口)={3,-7} HTTP={4}" -f `
        $Name, $state, $savedText, $ownerText, $codeText)
}

function Start-Worker {
    Write-Step2 "启动独立后台 Worker（python -m app.worker）"
    if (-not (Test-Path $Python)) {
        throw "找不到后端解释器：$Python`n请先执行：cd backend; uv sync"
    }

    $out = Join-Path $LogDir "worker.out.log"
    $err = Join-Path $LogDir "worker.err.log"
    Reset-Log $out
    Reset-Log $err

    $proc = Start-Process -FilePath $Python -ArgumentList @("-m", "app.worker") `
        -WorkingDirectory $BackendDir -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $out -RedirectStandardError $err

    Set-Content -Path (Join-Path $LogDir "worker.pid") -Value $proc.Id -Encoding ascii
    Write-Ok "pid=$($proc.Id)  日志 logs\worker.out.log / worker.err.log"
}

function Stop-Worker {
    $saved = Get-SavedPid -Name "worker"
    if ($saved -gt 0 -and (Test-PidAlive -ProcessId $saved)) {
        Write-Ok "停止 worker pid=$saved"
        Stop-ProcessTree -ProcessId $saved
        Start-Sleep -Milliseconds 500
        Write-Ok "worker 已停止"
    } else {
        Write-Ok "worker 未在运行"
    }
    Remove-Item (Join-Path $LogDir "worker.pid") -Force -ErrorAction SilentlyContinue
}

# ------------------------------------------------------------------ 入口

$doBackend  = $Target -in @("both", "backend", "all")
$doFrontend = $Target -in @("both", "frontend", "all")
$doWorker   = $Target -in @("worker", "all")

switch ($Action) {
    "start" {
        if ($doBackend) {
            $owner = Get-PortOwner -Port $BackendPort
            if ($owner -gt 0) { Write-Ok "后端已在运行（pid=$owner），跳过启动" } else { Start-Backend }
        }
        if ($doWorker) {
            $wpid = Get-SavedPid -Name "worker"
            if ($wpid -gt 0 -and (Test-PidAlive -ProcessId $wpid)) { Write-Ok "Worker 已在运行（pid=$wpid），跳过启动" } else { Start-Worker }
        }
        if ($doFrontend) {
            $owner = Get-PortOwner -Port $FrontendPort
            if ($owner -gt 0) { Write-Ok "前端已在运行（pid=$owner），跳过启动" } else { Start-Frontend }
        }
    }

    "stop" {
        Write-Step2 "停止服务"
        if ($doFrontend) { Stop-One -Name "frontend" -Port $FrontendPort }
        if ($doWorker)   { Stop-Worker }
        if ($doBackend)  { Stop-One -Name "backend"  -Port $BackendPort }
    }

    "restart" {
        Write-Step2 "重启服务"
        if ($doFrontend) { Stop-One -Name "frontend" -Port $FrontendPort }
        if ($doWorker)   { Stop-Worker }
        if ($doBackend)  { Stop-One -Name "backend"  -Port $BackendPort }
        if ($doBackend)  { Start-Backend }
        if ($doWorker)   { Start-Worker }
        if ($doFrontend) { Start-Frontend }
    }

    "status" {
        Write-Step2 "服务状态"
        if ($doBackend) {
            Show-One -Name "backend" -Port $BackendPort -Url "http://127.0.0.1:$BackendPort/api/v1/system/info"
        }
        if ($doWorker) {
            $wpid = Get-SavedPid -Name "worker"
            $alive = $wpid -gt 0 -and (Test-PidAlive -ProcessId $wpid)
            Write-Host ("  {0,-8} {1,-20} pid(记录)={2,-7}" -f "worker", $(if ($alive) { "运行中" } else { "未运行" }), $(if ($wpid -gt 0) { "$wpid" } else { "-" }))
        }
        if ($doFrontend) {
            Show-One -Name "frontend" -Port $FrontendPort -Url "http://127.0.0.1:$FrontendPort/"
        }
        Write-Host ""
        Write-Host "  日志：logs\ 下 backend.out/err.log、frontend.out/err.log、worker.out/err.log" -ForegroundColor DarkGray
        Write-Host "        （后端运行日志走 stderr，在 backend.err.log；out.log 只有启动横幅）" -ForegroundColor DarkGray
    }
}

if ($Action -eq "start" -or $Action -eq "restart") {
    Write-Host ""
    if ($doBackend)  { Write-Ok "后端 http://127.0.0.1:$BackendPort/docs" }
    if ($doFrontend) { Write-Ok "前端 http://127.0.0.1:$FrontendPort/" }
}
