param(
    [string]$AppDir = "C:\OfficePilot",
    [string]$PythonExe = "C:\OfficePilot\.venv\Scripts\python.exe"
)

$ErrorActionPreference = "Stop"

$BackupAction = New-ScheduledTaskAction -Execute $PythonExe -Argument "scripts/backup_pg_age.py" -WorkingDirectory $AppDir
$BackupTrigger = New-ScheduledTaskTrigger -Daily -At 2:00AM
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName "OfficePilot-EncryptedBackup" `
    -Action $BackupAction `
    -Trigger $BackupTrigger `
    -Settings $Settings `
    -Description "Sleep-safe pg_dump -> age -> rclone backup (runs on wake if missed)" `
    -Force

$DrillAction = New-ScheduledTaskAction -Execute $PythonExe -Argument "scripts/restore_drill_age.py" -WorkingDirectory $AppDir
$DrillTrigger = New-ScheduledTaskTrigger -Weekly -WeeksInterval 4 -DaysOfWeek Sunday -At 3:00AM

Register-ScheduledTask -TaskName "OfficePilot-MonthlyRestoreDrill" `
    -Action $DrillAction `
    -Trigger $DrillTrigger `
    -Settings $Settings `
    -Description "Monthly automated restore verification into disposable Postgres DB" `
    -Force

Write-Host "Registered OfficePilot-EncryptedBackup and OfficePilot-MonthlyRestoreDrill tasks."
