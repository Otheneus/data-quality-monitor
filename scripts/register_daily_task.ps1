# Register (or replace) a Windows scheduled task that runs the monitor every day.
#   .\scripts\register_daily_task.ps1 -At 06:30
#   Unregister-ScheduledTask -TaskName 'DataQualityMonitor' -Confirm:$false   # to remove
param([string]$At = '06:30', [string]$TaskName = 'DataQualityMonitor')
$script = Join-Path $PSScriptRoot 'run_daily.ps1'
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`""
$trigger = New-ScheduledTaskTrigger -Daily -At $At
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description 'Data-quality and reconciliation checks on the supply-chain warehouse' -Force | Out-Null
"Registered '$TaskName': daily at $At -> $script"
