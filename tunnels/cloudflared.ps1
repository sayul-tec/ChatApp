# Keep a cloudflared quick tunnel alive in the background.
# Retries every 60s if Cloudflare refuses/blocks the connection.
while ($true) {
    & "C:\Windows\System32\cloudflared.exe" tunnel --no-autoupdate --url http://localhost:8000 *>> "C:\Users\User\ChatApp\tunnels\cloudflared.log"
    Start-Sleep -Seconds 60
}
