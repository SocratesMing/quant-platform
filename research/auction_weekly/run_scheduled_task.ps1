param(
    [ValidateSet("Buy", "Exit")]
    [string]$Mode = "Buy",

    [ValidateRange(1, 2147483647)]
    [int]$AccountId = 2
)

$ErrorActionPreference = "Stop"

function Get-AuctionTaskCommand {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [string]$RootPath,

        [Parameter(Mandatory = $true)]
        [ValidateSet("Buy", "Exit")]
        [string]$Mode,

        [Parameter(Mandatory = $true)]
        [ValidateRange(1, 2147483647)]
        [int]$AccountId
    )

    $resolvedRoot = (Resolve-Path -LiteralPath $RootPath).Path.TrimEnd("\")
    $pythonPath = Join-Path $resolvedRoot "backend\.venv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
        throw "Python executable not found: $pythonPath"
    }

    $arguments = @(
        "research\auction_weekly\run_simulation_signal.py",
        "--account-id",
        [string]$AccountId
    )
    if ($Mode -eq "Exit") {
        $arguments += "--exit"
    }

    [pscustomobject]@{
        PythonPath = $pythonPath
        Arguments = $arguments
        WorkingDirectory = $resolvedRoot
    }
}

function Invoke-AuctionWeeklyTask {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [string]$RootPath,

        [Parameter(Mandatory = $true)]
        [ValidateSet("Buy", "Exit")]
        [string]$Mode,

        [Parameter(Mandatory = $true)]
        [ValidateRange(1, 2147483647)]
        [int]$AccountId
    )

    $command = Get-AuctionTaskCommand -RootPath $RootPath -Mode $Mode -AccountId $AccountId
    $logDirectory = Join-Path $RootPath "logs\auction_weekly"
    New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null

    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $stdoutPath = Join-Path $logDirectory ("{0}-{1}-{2}.out.log" -f $stamp, $Mode.ToLowerInvariant(), $AccountId)
    $stderrPath = Join-Path $logDirectory ("{0}-{1}-{2}.err.log" -f $stamp, $Mode.ToLowerInvariant(), $AccountId)

    $previousEncoding = $env:PYTHONIOENCODING
    $previousUnbuffered = $env:PYTHONUNBUFFERED
    try {
        $env:PYTHONIOENCODING = "utf-8"
        $env:PYTHONUNBUFFERED = "1"
        $process = Start-Process `
            -FilePath $command.PythonPath `
            -ArgumentList $command.Arguments `
            -WorkingDirectory $command.WorkingDirectory `
            -RedirectStandardOutput $stdoutPath `
            -RedirectStandardError $stderrPath `
            -WindowStyle Hidden `
            -Wait `
            -PassThru
    }
    finally {
        $env:PYTHONIOENCODING = $previousEncoding
        $env:PYTHONUNBUFFERED = $previousUnbuffered
    }

    [pscustomobject]@{
        ExitCode = $process.ExitCode
        StdoutPath = $stdoutPath
        StderrPath = $stderrPath
    }
}

if ($MyInvocation.InvocationName -ne ".") {
    $rootPath = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
    $result = Invoke-AuctionWeeklyTask -RootPath $rootPath -Mode $Mode -AccountId $AccountId
    if ($result.ExitCode -ne 0) {
        Write-Error ("AUCTION-FLOW5 {0} task failed with exit code {1}. See {2}" -f $Mode, $result.ExitCode, $result.StderrPath)
        exit $result.ExitCode
    }
}
