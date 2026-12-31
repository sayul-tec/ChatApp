# Keep a Cloudflare quick tunnel alive and publish its current public URL.
# Run with: powershell -NoProfile -ExecutionPolicy Bypass -File cloudflared_loop.ps1
$ErrorActionPreference = "Continue"
$root = $PSScriptRoot
$cloudflared = "C:\Windows\System32\cloudflared.exe"
$publicFile = Join-Path $root "..\cpp_frontend\build\server.public.txt"
$currentFile = Join-Path $root "current_public_url.txt"
$loopLog = Join-Path $root "cloudflared_loop.log"
$outLog = Join-Path $root "cloudflared.current.out.log"
$errLog = Join-Path $root "cloudflared.current.err.log"
$lockFile = Join-Path $root "cloudflared_loop.lock"

function Log([string]$text) {
    $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $text
    Add-Content -Path $loopLog -Value $line -Encoding utf8
}

# One loop per machine. A stale lock is ignored.
if (Test-Path $lockFile) {
    $old = Get-Content $lockFile -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($old -and (Get-Process -Id ([int]$old) -ErrorAction SilentlyContinue)) {
        Write-Host "Cloudflared loop is already running (PID $old)."
        exit 0
    }
}
Set-Content -Path $lockFile -Value $PID -Encoding ascii

try {
    Log "tunnel loop started (PID $PID)"
    while ($true) {
        # Clean up a stale quick-tunnel child from an earlier attempt.
        Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -match "trycloudflare|--url\s+http://(127\.0\.0\.1|localhost):8000" } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

        Remove-Item $outLog, $errLog -ErrorAction SilentlyContinue
        $args = @(
            "tunnel",
            "--url", "http://127.0.0.1:8000",
            "--no-autoupdate",
            "--protocol", "http2"
        )
        Log "connecting to Cloudflare quick tunnel"
        $proc = Start-Process -FilePath $cloudflared -ArgumentList $args -WindowStyle Hidden `
            -RedirectStandardOutput $outLog -RedirectStandardError $errLog -PassThru

        $url = $null
        for ($i = 0; $i -lt 60; $i++) {
            Start-Sleep -Seconds 1
            foreach ($log in @($errLog, $outLog)) {
                if (Test-Path $log) {
                    $match = Select-String -Path $log `
                        -Pattern "https://[a-zA-Z0-9-]+\.trycloudflare\.com" `
                        -ErrorAction SilentlyContinue | Select-Object -First 1
                    if ($match) {
                        $url = $match.Matches[0].Value
                        break
                    }
                }
            }
            if ($url) { break }
            if ($proc.HasExited) { break }
        }

        if ($url) {
            Set-Content -Path $publicFile -Value $url -Encoding ascii
            Set-Content -Path $currentFile -Value $url -Encoding ascii
            Log "public URL: $url (cloudflared PID $($proc.Id))"

            # Wait for the edge to start serving this tunnel.
            $healthy = $false
            for ($i = 0; $i -lt 30; $i++) {
                Start-Sleep -Seconds 2
                if ($proc.HasExited) { break }
                try {
                    $health = Invoke-RestMethod "$url/api/v1/health" -TimeoutSec 8 -ErrorAction Stop
                    if ($health.status -eq "ok") {
                        $healthy = $true
                        break
                    }
                } catch {
                    # The quick tunnel can take a few seconds to become reachable.
                }
            }
            if ($healthy) {
                Log "health check passed: $url"
            } else {
                Log "health check did not pass yet: $url"
            }
        } else {
            Log "no URL received; cloudflared PID $($proc.Id) exited=$($proc.HasExited)"
            if (Test-Path $errLog) {
                $tail = (Get-Content $errLog -Tail 8 -ErrorAction SilentlyContinue) -join " | "
                if ($tail) { Log "cloudflared stderr: $tail" }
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
