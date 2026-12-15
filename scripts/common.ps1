# Shared helpers. Dot-sourced by the other scripts; works on Windows PowerShell 5.1 and pwsh.
$ErrorActionPreference = 'Stop'
$AtlasRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $AtlasRoot
New-Item -ItemType Directory -Force -Path (Join-Path $AtlasRoot 'backups') | Out-Null

function Invoke-Compose {
    # docker writes progress to stderr, so judge success by exit code only.
    $ErrorActionPreference = 'Continue'
    & docker compose @args
    if ($LASTEXITCODE -ne 0) { throw "docker compose $($args -join ' ') failed (exit $LASTEXITCODE)" }
}

function Assert-Docker {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        throw 'Docker is not installed. Install Docker Desktop, then run this again.'
    }
    $ErrorActionPreference = 'Continue'
    & docker info --format '{{.ServerVersion}}' 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Docker is not running. Start Docker Desktop, then run this again.' }
}

function Assert-EnvFile {
    if (-not (Test-Path -LiteralPath (Join-Path $AtlasRoot '.env'))) {
        throw 'No .env file. Run scripts\setup.ps1 first.'
    }
}
