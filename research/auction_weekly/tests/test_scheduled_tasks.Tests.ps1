$ErrorActionPreference = "Stop"

$testDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$researchDir = Split-Path -Parent $testDir
$schedulePath = Join-Path $researchDir "task_schedule.ps1"
$runnerPath = Join-Path $researchDir "run_scheduled_task.ps1"
. $schedulePath
. $runnerPath

Describe "AUCTION-FLOW5 scheduled tasks" {
    $root = "D:\Code\quant-platform"
    $tasks = @(Get-AuctionWeeklyTaskDefinitions -RootPath $root -AccountId 2)

    It "defines exactly the buy and exit tasks" {
        $tasks.Name | Should Be @("QuantAuctionWeeklyBuy", "QuantAuctionWeeklyExit")
    }

    It "runs the buy task on Monday at 09:26" {
        $buy = $tasks | Where-Object { $_.Name -eq "QuantAuctionWeeklyBuy" }
        $buy.TriggerDay | Should Be "Monday"
        $buy.TriggerTime | Should Be "09:26"
        $buy.Mode | Should Be "Buy"
    }

    It "runs the exit task on Friday at 15:01" {
        $exit = $tasks | Where-Object { $_.Name -eq "QuantAuctionWeeklyExit" }
        $exit.TriggerDay | Should Be "Friday"
        $exit.TriggerTime | Should Be "15:01"
        $exit.Mode | Should Be "Exit"
    }

    It "uses the scheduled runner for account 2" {
        foreach ($task in $tasks) {
            $task.Arguments | Should Match ([regex]::Escape("run_scheduled_task.ps1"))
            $task.Arguments | Should Match ("-Mode {0}" -f $task.Mode)
            $task.Arguments | Should Match "-AccountId 2"
            $task.WorkingDirectory | Should Be $root
        }
    }
}

Describe "AUCTION-FLOW5 scheduled task runner" {
    $root = "D:\Code\quant-platform"

    It "runs the buy script for the configured account" {
        $command = Get-AuctionTaskCommand -RootPath $root -Mode "Buy" -AccountId 2
        $command.PythonPath | Should Match "backend\\\.venv\\Scripts\\python\.exe$"
        $command.Arguments | Should Be @(
            "research\auction_weekly\run_simulation_signal.py",
            "--account-id",
            "2"
        )
    }

    It "adds the exit flag only for the Friday exit task" {
        $command = Get-AuctionTaskCommand -RootPath $root -Mode "Exit" -AccountId 2
        $command.Arguments | Should Be @(
            "research\auction_weekly\run_simulation_signal.py",
            "--account-id",
            "2",
            "--exit"
        )
    }
}
