<#
.SYNOPSIS
    登录 Windows 后的自启入口：调用 serve.ps1 拉起前后端。

.DESCRIPTION
    由 scripts/install_autostart.ps1 注册的计划任务调用，也可以手动执行。
    服务本身由 serve.ps1 以脱离终端的方式启动，日志与 pid 都在 logs/ 下；
    本脚本只负责记录每次自启的时间和结果。

    自启场景把「启动前阻塞式行情同步」改成后台同步：否则登录后要等几分钟，
    数据源慢时还会因为 300 秒超时直接把后端启动失败。后台启动后仍会立即
    拉取一次行情，之后按 sync_interval_minutes 周期同步。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\autostart.ps1
#>

$ErrorActionPreference = "Stop"

$Root    = Split-Path -Parent $PSScriptRoot
$Serve   = Join-Path $PSScriptRoot "serve.ps1"
$LogDir  = Join-Path $Root "logs"
$LogFile = Join-Path $LogDir "autostart.log"

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
Set-Location -LiteralPath $Root

$code = 0
Start-Transcript -Path $LogFile -Append | Out-Null

try {
    Write-Host ("[{0}] 登录自启：开始启动量化平台（backend + frontend）" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"))

    if (-not (Test-Path -LiteralPath $Serve)) {
        throw "找不到 serve.ps1：$Serve"
    }

    # 登录时不让行情同步阻塞后端启动；同步改到后台执行，
    # 之后仍按 config.yaml 的 sync_interval_minutes 周期运行。
    $env:QUANT_SYNC_BLOCK_STARTUP = "false"

    # Windows PowerShell 5.1 的默认代码页是 GBK；固定 UTF-8，保证 logs\backend.err.log 中文可读。
    $env:PYTHONIOENCODING = "utf-8"

    & $Serve start
    if ($null -ne $LASTEXITCODE) { $code = $LASTEXITCODE }

    Write-Host ("[{0}] 登录自启：serve.ps1 结束，exit={1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $code)
}
catch {
    $code = 1
    Write-Host ("[{0}] 登录自启失败：{1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $_.Exception.Message)
}
finally {
    Stop-Transcript | Out-Null
}

exit $code
