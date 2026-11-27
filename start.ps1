$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) { throw 'Python environment is missing. Run .\setup.ps1 first.' }
    $configText = & $python -m app.setup --show
    if ($LASTEXITCODE -ne 0) { throw 'Invalid configuration. Check .env and data\settings.json.' }
    $config = $configText | ConvertFrom-Json
    if (-not $config.configured) { throw 'Administrator password is missing. Run .\setup.ps1 first.' }
    $listener = Get-NetTCPConnection -State Listen -LocalPort $config.port -ErrorAction SilentlyContinue
    if ($listener) {
        Write-Host ('Port ' + $config.port + ' already has a listener. Check http://127.0.0.1:' + $config.port + ' before starting another instance.')
        exit 1
    }
    Write-Host 'PC Sentinel runs one process. Leave this window open; press Ctrl+C to stop.'
    & $python -m app
    if ($LASTEXITCODE -ne 0) { throw 'PC Sentinel stopped with an error. Review data\sentinel.log.' }
} finally { Pop-Location }
