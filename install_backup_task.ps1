# Register a daily ChatApp backup task for the current Windows user.
# Run this once from PowerShell. It does not require administrator rights on
# most systems; if Windows denies task creation, run PowerShell as admin.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Python = Join-Path $Root "python_backend\venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python)) {
    $Python = (Get-Command python -ErrorAction Stop).Source
}
$Script = Join-Path $Root "backup_chatapp.py"
$TaskName = "ChatApp Daily Backup"
$Time = "03:30"
$Command = "`"$Python`" `"$Script`" --quiet"

New-Item -ItemType Directory -Force -Path (Join-Path $Root "backups") | Out-Null

try {
    $Action = New-ScheduledTaskAction -Execute $Python -Argument "`"$Script`" --quiet" -WorkingDirectory $Root
    $Trigger = New-ScheduledTaskTrigger -Daily -At $Time
    $Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "Create a local ChatApp database and uploads backup." -Force | Out-Null
    Write-Host "Registered '$TaskName' daily at $Time."
} catch {
    Write-Host "Scheduled task registration failed: $($_.Exception.Message)"
    Write-Host "Creating it with schtasks instead..."
    schtasks.exe /Create /TN $TaskName /TR $Command /SC DAILY /ST $Time /F | Out-Host
}
Write-Host "Backups are written to: $(Join-Path $Root 'backups')"
Write-Host "Run a manual backup with: backup_chatapp.bat"
