param(
    [Parameter(Mandatory = $true)]
    [string]$Path
)

# Restrict a private configuration file to the current user and SYSTEM.
# Uses icacls explicitly so the script is idempotent for non-admin file owners
# (Set-Acl can request SeSecurityPrivilege when replacing an ACL).
$ErrorActionPreference = "Stop"

$item = Get-Item -LiteralPath $Path -Force
if ($item.PSIsContainer) {
    throw "Refusing to apply file-only permissions to a directory: $Path"
}

$icacls = Join-Path $env:SystemRoot "System32\icacls.exe"
if (-not (Test-Path -LiteralPath $icacls)) {
    throw "icacls.exe was not found; cannot restrict private file permissions."
}
$sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value

function Invoke-Icacls {
    param([string[]]$Arguments)
    & $icacls @Arguments | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "icacls failed with exit code $LASTEXITCODE while securing private configuration."
    }
}

# Reset removes any stray explicit ACEs, inheritance:r strips inherited ACEs,
# and grant:r then grants full control only to the current user and SYSTEM.
Invoke-Icacls @($item.FullName, "/reset")
Invoke-Icacls @($item.FullName, "/inheritance:r")
Invoke-Icacls @($item.FullName, "/grant:r", "*${sid}:(F)", "*S-1-5-18:(F)")

Write-Output "Protected private file permissions: $($item.Name)"
