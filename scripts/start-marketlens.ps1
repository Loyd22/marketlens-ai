
# Sinisimulan ang MarketLens AI development services sa Windows.
# Patakbuhin ito mula sa project root gamit ang:
# .\scripts\start-marketlens.ps1

$ErrorActionPreference = "Stop"

# Hinahanap ang project root base sa location ng script.
$projectRoot = Split-Path -Parent $PSScriptRoot
$backendDir = Join-Path $projectRoot "backend"
$frontendDir = Join-Path $projectRoot "frontend"

# Ginagamit ang existing backend virtual environment.
$pythonExe = Join-Path $backendDir ".venv\Scripts\python.exe"
$workerFile = Join-Path $backendDir "app\cli\historical_refresh_worker.py"

# Tinitingnan kung available ang mga kailangang program at file.
if (-not (Test-Path $pythonExe)) {
    throw "Backend Python environment not found: $pythonExe"
}

if (-not (Test-Path $workerFile)) {
    throw "Historical refresh worker file not found: $workerFile"
}

if (-not (Test-Path (Join-Path $frontendDir "node_modules"))) {
    throw "Frontend dependencies missing. Run npm install in frontend."
}

foreach ($commandName in @("docker", "npm.cmd", "powershell.exe")) {
    if (-not (Get-Command $commandName -ErrorAction SilentlyContinue)) {
        throw "Required command not found: $commandName"
    }
}

# Nagbubukas ng hiwalay na PowerShell window para sa isang service.
function Start-MarketLensTerminal {
    param(
        [Parameter(Mandatory = $true)]
        [string] $ServiceName,

        [Parameter(Mandatory = $true)]
        [string] $WorkingDirectory,

        [Parameter(Mandatory = $true)]
        [string] $Command
    )

    # Ipinapakita ang service name bago patakbuhin ang command.
    $scriptText = @"
`$Host.UI.RawUI.WindowTitle = 'MarketLens - $ServiceName'
Write-Host 'MarketLens: $ServiceName' -ForegroundColor Cyan
$Command
"@

    # Pinoprotektahan ang quotes at spaces sa Windows command paths.
    $encodedCommand = [Convert]::ToBase64String(
        [Text.Encoding]::Unicode.GetBytes($scriptText)
    )

    # Hiwalay ang process para hindi magsabay sa FastAPI ang worker.
    Start-Process `
        -FilePath "powershell.exe" `
        -WorkingDirectory $WorkingDirectory `
        -ArgumentList @("-NoExit", "-EncodedCommand", $encodedCommand)
}

# Sinisimulan muna ang existing local PostgreSQL container.
Push-Location $projectRoot

try {
    docker compose up -d postgres

    if ($LASTEXITCODE -ne 0) {
        throw "Failed to start the MarketLens PostgreSQL container."
    }
}
finally {
    Pop-Location
}

# Ginagawang safe ang Python path kapag may spaces sa folder.
$quotedPython = "'" + $pythonExe.Replace("'", "''") + "'"

# FastAPI: nagbibigay ng market-data API sa React dashboard.
Start-MarketLensTerminal `
    -ServiceName "FastAPI" `
    -WorkingDirectory $backendDir `
    -Command "& $quotedPython -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000"

# Historical worker: awtomatikong pinoproseso ang pending downloads.
Start-MarketLensTerminal `
    -ServiceName "Historical Worker" `
    -WorkingDirectory $backendDir `
    -Command "& $quotedPython -m app.cli.historical_refresh_worker --poll-seconds 10"

# React: nagsisilbi sa local trading research dashboard.
Start-MarketLensTerminal `
    -ServiceName "React Frontend" `
    -WorkingDirectory $frontendDir `
    -Command "npm.cmd run dev -- --host 127.0.0.1"

Write-Host ""
Write-Host "MarketLens services launched." -ForegroundColor Green
Write-Host "Dashboard: http://127.0.0.1:5173"
Write-Host "API:       http://127.0.0.1:8000/docs"
Write-Host ""
Write-Host "Check the three service windows for startup errors."
Write-Host "Close or stop them individually when finished."
