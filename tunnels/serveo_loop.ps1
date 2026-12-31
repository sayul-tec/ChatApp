# Keep a Serveo SSH tunnel alive and publish its current public URL.
# Run with: powershell -NoProfile -ExecutionPolicy Bypass -File serveo_loop.ps1
$ErrorActionPreference = "Continue"
$root = $PSScriptRoot
$ssh = "C:\Windows\System32\OpenSSH\ssh.exe"
$publicFile = Join-Path $root "..\cpp_frontend\build\server.public.txt"
$currentFile = Join-Path $root "current_public_url.txt"
$loopLog = Join-Path $root "serveo_loop.log"
$outLog = Join-Path $root "serveo.current.out.log"
$errLog = Join-Path $root "serveo.current.err.log"
$lockFile = Join-Path $root "serveo_loop.lock"

function Log([string]$text) {
    $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $text
    Add-Content -Path $loopLog -Value $line -Encoding utf8
}

# One loop per machine. A stale lock is ignored.
if (Test-Path $lockFile) {
    $old = Get-Content $lockFile -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($old -and (Get-Process -Id ([int]$old) -ErrorAction SilentlyContinue)) {
        Write-Host "Serveo loop is already running (PID $old)."
        exit 0
    }
}
Set-Content -Path $lockFile -Value $PID -Encoding ascii

try {
    Log "tunnel loop started (PID $PID)"
    while ($true) {
        # Clean up a stale child from an earlier attempt.
        Get-CimInstance Win32_Process -Filter "Name='ssh.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -match "serveo\.net" } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

        Remove-Item $outLog, $errLog -ErrorAction SilentlyContinue
        $args = @(
            "-o", "StrictHostKeyChecking=accept-new",
            "-o", "ConnectTimeout=20",
            "-o", "ServerAliveInterval=30",
            "-o", "ServerAliveCountMax=3",
            "-o", "ExitOnForwardFailure=yes",
            "-R", "80:127.0.0.1:8000",
            "serveo.net"
        )
        Log "connecting to serveo.net"
        $proc = Start-Process -FilePath $ssh -ArgumentList $args -WindowStyle Hidden `
            -RedirectStandardOutput $outLog -RedirectStandardError $errLog -PassThru

        $url = $null
        for ($i = 0; $i -lt 45; $i++) {
            Start-Sleep -Seconds 1
            if (Test-Path $outLog) {
                $match = Select-String -Path $outLog `
                    -Pattern "https://[a-zA-Z0-9.-]+\.serveousercontent\.com" `
                    -ErrorAction SilentlyContinue | Select-Object -First 1
                if ($match) {
                    $url = $match.Matches[0].Value
                    break
                }
            }
            if ($proc.HasExited) { break }
        }

        if ($url) {
            Set-Content -Path $publicFile -Value $url -Encoding ascii
            Set-Content -Path $currentFile -Value $url -Encoding ascii
            Log "public URL: $url (ssh PID $($proc.Id))"
        } else {
            Log "no URL received; ssh PID $($proc.Id) exited=$($proc.HasExited)"
            if (Test-Path $errLog) {
                $tail = (Get-Content $errLog -Tail 8 -ErrorAction SilentlyContinue) -join " | "
                if ($tail) { Log "ssh stderr: $tail" }
            }
        }

        if (-not $proc.HasExited) { $proc.WaitForExit() }
        Log "tunnel closed (exit code $($proc.ExitCode)); retrying in 5s"
        Start-Sleep -Seconds 5
    }
}
finally {
    Remove-Item $lockFile -ErrorAction SilentlyContinue
    Log "tunnel loop stopped"
}
