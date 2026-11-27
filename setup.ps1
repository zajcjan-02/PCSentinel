param([switch]$SetPassword, [switch]$Firewall, [switch]$AutoStart)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    if (-not (Test-Path -LiteralPath '.venv\Scripts\python.exe')) {
        py -3.12 -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 is required by this setup script. Install it or create .venv with Python 3.11+.' }
    }
    & .\.venv\Scripts\python.exe -m pip --isolated install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
    if (-not (Test-Path -LiteralPath '.env')) { Copy-Item -LiteralPath '.env.example' -Destination '.env' }
    $setupArguments = @('-m', 'app.setup')
    if ($SetPassword) { $setupArguments += '--password' }
    & .\.venv\Scripts\python.exe @setupArguments
    if ($LASTEXITCODE -ne 0) { throw 'Administrator setup failed.' }
    $config = (& .\.venv\Scripts\python.exe -m app.setup --show | ConvertFrom-Json)
    if ($Firewall) {
        # Explicit user-run opt-in; only Private networks and the directly connected subnet.
        New-NetFirewallRule -DisplayName 'PC Sentinel (Private LAN only)' -Direction Inbound -Action Allow -Protocol TCP -LocalPort $config.port -RemoteAddress LocalSubnet -Profile Private -Program $config.python_executable
    }
    if ($AutoStart) {
        $sentinelUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
        $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + (Join-Path $PSScriptRoot 'start.ps1') + '"') -WorkingDirectory $PSScriptRoot
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $sentinelUser
        $principal = New-ScheduledTaskPrincipal -UserId $sentinelUser -LogonType Interactive -RunLevel Limited
        $taskSettings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
        Register-ScheduledTask -TaskName 'PC Sentinel' -Action $action -Trigger $trigger -Principal $principal -Settings $taskSettings -Description 'Read-only local hardware monitoring after sign-in' -Force | Out-Null
        Write-Host 'Optional sign-in task registered without administrator run level.'
    }
    Write-Host 'Setup complete. Start with .\start.ps1'
} finally { Pop-Location }
