<#
.SYNOPSIS
    注册 / 查看 / 删除「登录 Windows 后自动启动量化平台」的计划任务。

.DESCRIPTION
    计划任务在用户登录后延迟若干秒执行 scripts/autostart.ps1，
    再由它调用 serve.ps1 拉起后端（默认 8081）与前端（默认 5175）。
    服务脱离终端运行，关闭终端不影响；日志与 pid 在 logs/ 下。

.PARAMETER Action
    install | status | run | remove，默认 status。

.PARAMETER TaskName
    计划任务名，默认 QuantPlatformAutoStart。

.PARAMETER DelaySeconds
    登录后延迟多少秒再启动，默认 30 秒，给网络 / 磁盘 / PATH 留出时间。

.PARAMETER Force
    已存在同名任务时覆盖重建（仅 install 使用）。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1 -Action install

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1 -Action status

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1 -Action run

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1 -Action remove
#>

[CmdletBinding()]
param(
    [ValidateSet('install', 'status', 'run', 'remove')]
    [string]$Action = 'status',

    [string]$TaskName = 'QuantPlatformAutoStart',

    [int]$DelaySeconds = 30,

    [switch]$Force
)

$ErrorActionPreference = 'Stop'

$Root        = Split-Path -Parent $PSScriptRoot
$Wrapper     = Join-Path $PSScriptRoot 'autostart.ps1'
$Serve       = Join-Path $PSScriptRoot 'serve.ps1'
$Python      = Join-Path $Root 'backend\.venv\Scripts\python.exe'
$NodeModules = Join-Path $Root 'frontend\node_modules'
$LogDir      = Join-Path $Root 'logs'

function Write-Info([string]$Message) { Write-Host "[info] $Message" -ForegroundColor Cyan }
function Write-Ok([string]$Message)   { Write-Host "[ok]   $Message" -ForegroundColor Green }
function Write-Warn([string]$Message) { Write-Host "[warn] $Message" -ForegroundColor Yellow }
function Write-Err([string]$Message)  { Write-Host "[error] $Message" -ForegroundColor Red }

function Get-UserIdentity {
    if ($env:USERDOMAIN) { return "$env:USERDOMAIN\$env:USERNAME" }
    return $env:USERNAME
}

function Assert-Environment {
    foreach ($path in @($Wrapper, $Serve, $Python)) {
        if (-not (Test-Path -LiteralPath $path)) {
            throw "缺少文件：$path"
        }
    }
    if (-not (Test-Path -LiteralPath $NodeModules)) {
        throw "前端依赖未安装，请先执行：cd frontend; npm install"
    }
    if (-not (Get-Command npm.cmd -ErrorAction SilentlyContinue)) {
        throw "找不到 npm，请确认 Node.js 已安装并在 PATH 中"
    }
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
}

function Get-TaskObject {
    return Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
}

function New-AutostartTask {
    if (-not (Get-Command Register-ScheduledTask -ErrorAction SilentlyContinue)) {
        throw '当前系统不支持 Register-ScheduledTask（需 Windows 8 / Server 2012 及以上）'
    }

    $psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    if (-not (Test-Path -LiteralPath $psExe)) { $psExe = 'powershell.exe' }

    $argLine = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "{0}"' -f $Wrapper
    $action = New-ScheduledTaskAction -Execute $psExe -Argument $argLine -WorkingDirectory $Root

    $trigger = New-ScheduledTaskTrigger -AtLogOn -User (Get-UserIdentity)
    if ($DelaySeconds -gt 0) {
        $trigger.Delay = 'PT{0}S' -f $DelaySeconds
    }

    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 15) `
        -MultipleInstances IgnoreNew `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

    $principal = New-ScheduledTaskPrincipal -UserId (Get-UserIdentity) -LogonType Interactive -RunLevel Limited

    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
        -Settings $settings -Principal $principal `
        -Description '登录 Windows 后自动启动量化研究平台（后端 8081 + 前端 5175）' `
        -Force:$Force | Out-Null
}

function Show-TriggerText($Task) {
    if (-not $Task) { return '-' }
    $parts = foreach ($item in $Task.Triggers) {
        $seconds = 0
        if ($item.Delay -and ($item.Delay -match 'PT(\d+)S')) { $seconds = [int]$Matches[1] }
        "登录时（延迟 ${seconds}s）"
    }
    return ($parts -join '; ')
}

switch ($Action) {
    'install' {
        Assert-Environment
        if ($DelaySeconds -lt 0 -or $DelaySeconds -gt 600) {
            throw "DelaySeconds 应在 0-600 之间（当前：$DelaySeconds）"
        }
        $existing = Get-TaskObject
        if ($existing -and -not $Force) {
            Write-Warn "计划任务 [$TaskName] 已存在；如需覆盖请加 -Force"
            Write-Info ("当前状态：" + $existing.State)
            exit 2
        }

        New-AutostartTask
        $task = Get-TaskObject
        $info = Get-ScheduledTaskInfo -TaskName $TaskName
        Write-Ok "已注册计划任务 [$TaskName]"
        Write-Info ("触发：" + (Show-TriggerText $task))
        Write-Info "下次运行：下次登录 Windows 时自动触发（无固定时间）"
        Write-Info "工作目录：$Root"
        Write-Info "执行脚本：$Wrapper"
        Write-Info "启动日志：$LogDir\autostart.log"
        Write-Info "服务日志：$LogDir\backend.err.log / frontend.out.log"
        Write-Info "查看状态：powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1 -Action status"
    }

    'status' {
        $task = Get-TaskObject
        if (-not $task) {
            Write-Warn "未找到计划任务 [$TaskName]，可执行 -Action install 创建"
            exit 1
        }
        $info = Get-ScheduledTaskInfo -TaskName $TaskName
        $actionInfo = $task.Actions | Select-Object -First 1
        $lastRun = if ($info.LastRunTime -and $info.LastRunTime.Year -gt 2000) {
            "$($info.LastRunTime)  结果代码：$($info.LastTaskResult)"
        } else {
            '尚未运行'
        }
        $nextRun = if ($info.NextRunTime) { $info.NextRunTime } else { '下次登录 Windows 时自动触发（无固定时间）' }
        Write-Ok "任务 [$TaskName] 已注册，状态：$($task.State)"
        Write-Info ("触发：" + (Show-TriggerText $task))
        Write-Info ("上次运行：" + $lastRun)
        Write-Info ("下次运行：" + $nextRun)
        Write-Info ("工作目录：" + $actionInfo.WorkingDirectory)
        Write-Info ("执行：" + $actionInfo.Execute + ' ' + $actionInfo.Arguments)
        Write-Info "启动日志：$LogDir\autostart.log"
    }

    'run' {
        Assert-Environment
        Write-Info "立即执行一次自启脚本（等同登录触发），首次启动可能需要 1-5 分钟..."
        & $Wrapper
        $code = $LASTEXITCODE
        if ($null -eq $code) { $code = 0 }
        if ($code -eq 0) {
            Write-Ok "自启脚本执行完成；可用 ./scripts/serve.ps1 status 查看服务状态"
        }
        else {
            Write-Err "自启脚本失败（exit code $code），请查看 logs\autostart.log"
        }
        exit $code
    }

    'remove' {
        $task = Get-TaskObject
        if (-not $task) {
            Write-Warn "未找到计划任务 [$TaskName]，无需删除"
            exit 0
        }
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Ok "已删除计划任务 [$TaskName]（服务当前不会被停止）"
    }
}
