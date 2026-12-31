# Keeps the srv.us permanent tunnel up for the ChatApp backend.
# Permanent URL: https://2kgu4falq6bnehly336awymn64.srv.us  (stable per SSH key + tunnel id 1)
$log = Join-Path $PSScriptRoot "srvus.log"
$publicUrl = "https://2kgu4falq6bnehly336awymn64.srv.us"
$publicFile = Join-Path $PSScriptRoot "..\cpp_frontend\build\server.public.txt"
$currentFile = Join-Path $PSScriptRoot "current_public_url.txt"
$sendFile = Join-Path $PSScriptRoot "..\send_to_friends\ChatAppClient\server.txt"
Set-Content -Path $publicFile -Value $publicUrl -Encoding ascii
Set-Content -Path $currentFile -Value $publicUrl -Encoding ascii
Set-Content -Path $sendFile -Value $publicUrl -Encoding ascii

$lockFile = Join-Path $PSScriptRoot "srvus_loop.lock"
if (Test-Path $lockFile) {
    $old = Get-Content $lockFile -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($old -and (Get-Process -Id ([int]$old) -ErrorAction SilentlyContinue)) {
        Write-Host "srv.us loop is already running (PID $old)."
        exit 0
    }
}
$existing = Get-CimInstance Win32_Process -Filter "Name='ssh.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match 'srv\.us' -and $_.CommandLine -match '127\.0\.0\.1:8000' }
if ($existing) {
    Write-Host "srv.us SSH tunnel is already running (PID $($existing.ProcessId -join ', '))."
    exit 0
}
Set-Content -Path $lockFile -Value $PID -Encoding ascii

# srv.us closes tunnels that look idle. A tiny request through the public
# address every minute keeps the forwarding session alive between chats.
$keepalive = Start-Job -ScriptBlock {
    param($url)
    while ($true) {
        try { Invoke-WebRequest -UseBasicParsing "$url/api/v1/health" -TimeoutSec 20 | Out-Null } catch { }
        Start-Sleep -Seconds 60
    }
} -ArgumentList $publicUrl

try {
    while ($true) {
        "=== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') connecting ===" *>> $log
        ssh -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -o ExitOnForwardFailure=yes -i "$env:USERPROFILE\.ssh\id_ed25519" -R 1:127.0.0.1:8000 srv.us *>> $log
        "=== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') disconnected, retrying in 3s ===" *>> $log
        Start-Sleep -Seconds 3
    }
}
finally {
    Remove-Item $lockFile -ErrorAction SilentlyContinue
}
