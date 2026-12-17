param(
    [string]$AppDir = "C:\OfficePilot",
    [string]$NssmExe = "nssm.exe"
)

$ErrorActionPreference = "Stop"
$Py = Join-Path $AppDir ".venv\Scripts\python.exe"
$Uvicorn = Join-Path $AppDir ".venv\Scripts\uvicorn.exe"

$Services = @(
    @{ Name = "OfficePilot-Core"; Bin = $Uvicorn; Args = "apps.core.app.main:app --host 127.0.0.1 --port 8000" },
    @{ Name = "OfficePilot-Worker"; Bin = $Py; Args = "-m apps.workers.queue_worker" },
    @{ Name = "OfficePilot-Desktop"; Bin = $Py; Args = "-m apps.desktop_agent.service" },
    @{ Name = "OfficePilot-Discord"; Bin = $Py; Args = "-m apps.telegram_gateway.main" },
    @{ Name = "OfficePilot-Reminders"; Bin = $Py; Args = "-m apps.workers.hr_reminders" },
    @{ Name = "OfficePilot-Backup"; Bin = $Py; Args = "-m apps.workers.backup_worker" }
)

foreach ($svc in $Services) {
    & $NssmExe install $svc.Name $svc.Bin $svc.Args
    & $NssmExe set $svc.Name AppDirectory $AppDir
    & $NssmExe set $svc.Name Start SERVICE_AUTO_START
    & $NssmExe set $svc.Name AppExit Default Restart
    & $NssmExe set $svc.Name AppRestartDelay 3000
}

Write-Host "Installed OfficePilot native Windows services via NSSM. Start with: nssm start OfficePilot-Core"
