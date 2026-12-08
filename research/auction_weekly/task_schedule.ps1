function Get-AuctionWeeklyTaskDefinitions {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [string]$RootPath,

        [Parameter(Mandatory = $true)]
        [ValidateRange(1, 2147483647)]
        [int]$AccountId
    )

    $resolvedRoot = (Resolve-Path -LiteralPath $RootPath).Path.TrimEnd("\")
    $runnerPath = Join-Path $resolvedRoot "research\auction_weekly\run_scheduled_task.ps1"
    $powershellPath = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"

    $definitions = @(
        [pscustomobject]@{
            Name = "QuantAuctionWeeklyBuy"
            Description = "AUCTION-FLOW5: Monday 09:26 generate, push, and execute the weekly five-stock signal"
            TriggerDay = "Monday"
            TriggerTime = "09:26"
            Mode = "Buy"
            AccountId = $AccountId
            Execute = $powershellPath
            WorkingDirectory = $resolvedRoot
        },
        [pscustomobject]@{
            Name = "QuantAuctionWeeklyExit"
            Description = "AUCTION-FLOW5: Friday 15:01 close the weekly simulation position"
            TriggerDay = "Friday"
            TriggerTime = "15:01"
            Mode = "Exit"
            AccountId = $AccountId
            Execute = $powershellPath
            WorkingDirectory = $resolvedRoot
        }
    )

    foreach ($definition in $definitions) {
        $definition | Add-Member -NotePropertyName Arguments -NotePropertyValue (
            '-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "{0}" -Mode {1} -AccountId {2}' -f (
                $runnerPath,
                $definition.Mode,
                $definition.AccountId
            )
        )
        $definition
    }
}
