# 豆粕（M）多模型日频信号系统 —— Windows 计划任务注册脚本
#
# 功能：注册「工作日 14:45」自动运行每日信号流水线（scripts\run_daily.py）的计划任务。
# 兼容：Windows PowerShell 5.1 / PowerShell 7（本文件以 UTF-8 BOM 保存，保证 5.1 中文正常）。
#
# 用法（在项目根目录或任意目录均可执行）：
#   安装任务（默认工作日 14:45，任务名 SoybeanMealDailySignal）：
#       powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Action install
#   查看任务状态 / 最近运行结果：
#       powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Action status
#   立即手动运行一次（验证环境）：
#       powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Action run
#   删除任务：
#       powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Action remove
#
# 参数：
#   -Action      install | status | run | remove（默认 status）
#   -Time        触发时间，默认 "14:45"
#   -TaskName    计划任务名，默认 "SoybeanMealDailySignal"
#   -Python      Python 解释器，默认 "C:\App\Python\Python312\python.exe"
#   -Force       已存在同名任务时覆盖重建（install 时）
#
# 说明 / 注意事项：
#   1. 计划任务默认以「当前登录用户」身份运行，需要该用户已登录且项目/data 目录可写；
#      若提示权限不足，请用管理员身份打开 PowerShell 再执行 install。
#   2. 任务只在周一到周五触发；节假日 / 非交易日 run_daily.py 会自动降级到最近交易日并
#      在报告「数据质量与降级说明」中标注，不会报错退出。
#   3. 运行日志默认追加到项目 logs\daily_task.log（脚本会自动创建目录）。
#   4. 14:45 为盘中预览（5 分钟线合成）；若当天数据源异常，信号会自动降级为日线收盘。
#   5. 修改触发时间/参数后重新执行 install 即可（-Force 覆盖）。
#   6. 想确认任务是否真正执行：-Action status 查看 LastRunTime / LastTaskResult。

[CmdletBinding()]
param(
    [ValidateSet('install', 'status', 'run', 'remove')]
    [string]$Action = 'status',
    [string]$Time = '14:45',
    [string]$TaskName = 'SoybeanMealDailySignal',
    [string]$Python = 'C:\App\Python\Python312\python.exe',
    [switch]$Force
)

$ErrorActionPreference = 'Stop'

# 项目根目录 = 本脚本的上一级目录（scripts\register_task.ps1 → 项目根）
$Root = Split-Path -Parent $PSScriptRoot
$RunDaily = Join-Path $Root 'scripts\run_daily.py'
$LogDir = Join-Path $Root 'logs'
$LogFile = Join-Path $LogDir 'daily_task.log'

function Write-Info([string]$Message) { Write-Host "[info] $Message" -ForegroundColor Cyan }
function Write-Ok([string]$Message) { Write-Host "[ok]   $Message" -ForegroundColor Green }
function Write-Warn([string]$Message) { Write-Host "[warn] $Message" -ForegroundColor Yellow }
function Write-Err([string]$Message) { Write-Host "[error] $Message" -ForegroundColor Red }

function Assert-Environment {
    if (-not (Test-Path -LiteralPath $Python)) {
        throw "未找到 Python 解释器：$Python（可用 -Python 参数指定）"
    }
    if (-not (Test-Path -LiteralPath $RunDaily)) {
        throw "未找到脚本：$RunDaily"
    }
    if (-not (Test-Path -LiteralPath $LogDir)) {
        New-Item -ItemType Directory -Path $LogDir | Out-Null
    }
}

function Get-TaskObject {
    if (Get-Command Get-ScheduledTask -ErrorAction SilentlyContinue) {
        return Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    }
    return $null
}

function New-DailyTask {
    if (-not (Get-Command Register-ScheduledTask -ErrorAction SilentlyContinue)) {
        throw '当前系统不支持 Register-ScheduledTask（需 Windows 8 / Server 2012 及以上）'
    }
    # 用 powershell.exe 包一层：设定工作目录 + 把 stdout/stderr 追加到 logs\daily_task.log
    $psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    if (-not (Test-Path -LiteralPath $psExe)) { $psExe = 'powershell.exe' }
    $inner = "Set-Location -LiteralPath '{0}'; & '{1}' '{2}' *>> '{3}'" -f $Root, $Python, $RunDaily, $LogFile
    $argLine = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "' + $inner + '"'
    $action = New-ScheduledTaskAction -Execute $psExe -Argument $argLine -WorkingDirectory $Root
    $trigger = New-ScheduledTaskTrigger -Weekly -WeeksInterval 1 `
        -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday -At $Time
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Hours 1) `
        -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
        -Settings $settings -Principal $principal -Description '豆粕多模型日频信号：工作日 14:45 生成信号与中文日报' -Force:$Force |
        Out-Null
}

switch ($Action) {
    'install' {
        Assert-Environment
        if (-not ($Time -match '^\d{1,2}:\d{2}$')) {
            throw "时间格式应为 HH:MM，例如 14:45（当前：$Time）"
        }
        $existing = Get-TaskObject
        if ($existing -and -not $Force) {
            Write-Warn "计划任务 [$TaskName] 已存在；如需覆盖请加 -Force"
            Write-Info "当前触发时间：$((Get-ScheduledTaskInfo -TaskName $TaskName).NextRunTime)"
            exit 2
        }
        New-DailyTask
        $info = Get-ScheduledTaskInfo -TaskName $TaskName
        Write-Ok "已注册计划任务 [$TaskName]：周一至周五 $Time 运行"
        Write-Info "工作目录：$Root"
        Write-Info "执行命令：$Python `"$RunDaily`""
        Write-Info ("下次运行：" + $info.NextRunTime)
        Write-Info "运行日志：$LogFile（stdout/stderr 追加写入，单文件持续增长）"
        Write-Info "查看状态：powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Action status"
    }
    'status' {
        $task = Get-TaskObject
        if (-not $task) {
            Write-Warn "未找到计划任务 [$TaskName]，可执行 -Action install 创建"
            exit 1
        }
        $info = Get-ScheduledTaskInfo -TaskName $TaskName
        $trigger = ($task.Triggers | ForEach-Object {
                "周$(([string]$_.DaysOfWeek)) $($_.StartBoundary)"
            }) -join '; '
        Write-Ok "任务 [$TaskName] 已注册"
        Write-Info "触发：" + $trigger
        Write-Info ("上次运行：" + $info.LastRunTime + "  结果代码：" + $info.LastTaskResult)
        Write-Info ("下次运行：" + $info.NextRunTime)
        Write-Info ("工作目录：" + (($task.Actions | Select-Object -First 1).WorkingDirectory))
        Write-Info ("执行：" + (($task.Actions | Select-Object -First 1).Execute) + ' ' + (($task.Actions | Select-Object -First 1).Arguments))
    }
    'run' {
        Assert-Environment
        Write-Info "手动运行一次每日流水线（模拟计划任务环境）..."
        Push-Location $Root
        try {
            & $Python (Join-Path $Root 'scripts\run_daily.py')
            $code = $LASTEXITCODE
        }
        finally {
            Pop-Location
        }
        if ($code -eq 0) { Write-Ok '运行成功' } else { Write-Err "运行失败（exit code $code）" }
        exit $code
    }
    'remove' {
        $task = Get-TaskObject
        if (-not $task) {
            Write-Warn "未找到计划任务 [$TaskName]，无需删除"
            exit 0
        }
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Ok "已删除计划任务 [$TaskName]"
    }
}
