param(
    [ValidateRange(1, 2147483647)]
    [int]$AccountId = 2,

    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"

$researchDir = $PSScriptRoot
$rootPath = (Resolve-Path (Join-Path $researchDir "..\..")).Path
. (Join-Path $researchDir "task_schedule.ps1")

$definitions = @(Get-AuctionWeeklyTaskDefinitions -RootPath $rootPath -AccountId $AccountId)

if ($Uninstall) {
    foreach ($definition in $definitions) {
        if (Get-ScheduledTask -TaskName $definition.Name -ErrorAction SilentlyContinue) {
            Unregister-ScheduledTask -TaskName $definition.Name -Confirm:$false
            Write-Host ("Removed scheduled task: {0}" -f $definition.Name)
        }
    }
    exit 0
}

$currentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30) `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 5) `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries

foreach ($definition in $definitions) {
    $action = New-ScheduledTaskAction `
        -Execute $definition.Execute `
        -Argument $definition.Arguments `
        -WorkingDirectory $definition.WorkingDirectory
    $trigger = New-ScheduledTaskTrigger `
        -Weekly `
        -DaysOfWeek $definition.TriggerDay `
        -At $definition.TriggerTime

    Register-ScheduledTask `
        -TaskName $definition.Name `
        -Description $definition.Description `
        -Action $action `
        -Trigger $trigger `
        -Settings $settings `
        -Principal $principal `
        -Force | Out-Null

    Write-Host (
        "Installed {0}: {1} at {2}, account {3}" -f (
            $definition.Name,
            $definition.TriggerDay,
            $definition.TriggerTime,
            $definition.AccountId
        )
    )
}
