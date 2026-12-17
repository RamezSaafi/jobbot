# Registers the Windows Task Scheduler job for jobbot (runs as you, only while you are logged on). Default: every day at 08:00 and 20:00.
# Usage:  powershell -ExecutionPolicy Bypass -File install_schedule.ps1 [-Times "08:00","20:00"]
# Remove: Unregister-ScheduledTask -TaskName jobbot-daily -Confirm:$false
param([string[]]$Times = @("08:00", "20:00"))

$bat = Join-Path $PSScriptRoot "run_daily.bat"
# Another copy of jobbot may already have this schedule: never replace it silently.
$old = Get-ScheduledTask -TaskName "jobbot-daily" -ErrorAction SilentlyContinue
if ($old -and $old.Actions[0].Execute.Trim('"') -ne $bat) { Write-Host "Stopped: 'jobbot-daily' already runs $($old.Actions[0].Execute). Remove that task first."; exit 1 }
$action = New-ScheduledTaskAction -Execute $bat -WorkingDirectory $PSScriptRoot
$triggers = @($Times | ForEach-Object { New-ScheduledTaskTrigger -Daily -At $_ })
# StartWhenAvailable: if the PC was off at the scheduled time, run as soon as it is on again.
# IgnoreNew: if the previous run is still going when the next time comes, skip instead of starting a second copy.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 3)
Register-ScheduledTask -TaskName "jobbot-daily" -Action $action -Trigger $triggers -Settings $settings -Description "Fetch, score and prepare job applications (twice a day)" -Force | Out-Null
Get-ScheduledTask -TaskName "jobbot-daily" | Select-Object TaskName, State
(Get-ScheduledTask -TaskName "jobbot-daily").Triggers | ForEach-Object { "trigger: daily at " + ([datetime]$_.StartBoundary).ToString("HH:mm") }
