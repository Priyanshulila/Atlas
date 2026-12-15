# Create .env (first run only), build the images and start ATLAS.
param([switch]$EnvOnly)
. "$PSScriptRoot\common.ps1"

function New-Secret {
    $bytes = New-Object byte[] 24
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    -join ($bytes | ForEach-Object { $_.ToString('x2') })
}

if (-not $EnvOnly) { Assert-Docker }

$envPath = Join-Path $AtlasRoot '.env'
if (Test-Path -LiteralPath $envPath) {
    Write-Host '.env already exists; keeping it.'
    # Settings added by newer versions of ATLAS are appended, existing values are never changed.
    $present = @(Get-Content -LiteralPath $envPath | ForEach-Object { if ($_ -match '^([A-Z_]+)=') { $Matches[1] } })
    $added = @()
    foreach ($line in Get-Content -LiteralPath (Join-Path $AtlasRoot '.env.example')) {
        if ($line -match '^([A-Z_]+)=(.*)$' -and ($present -notcontains $Matches[1])) {
            $value = if ($Matches[2] -eq '__GENERATE__') { New-Secret } else { $Matches[2] }
            $added += "$($Matches[1])=$value"
            Write-Host "Added missing setting: $($Matches[1])"
        }
    }
    if ($added.Count -gt 0) {
        $text = [System.IO.File]::ReadAllText($envPath)
        if (-not $text.EndsWith("`n")) { $text += "`n" }
        [System.IO.File]::WriteAllText($envPath, $text + (($added -join "`n") + "`n"), (New-Object System.Text.UTF8Encoding $false))
    }
} else {
    if (-not $EnvOnly) {
        # A new password cannot open an existing database volume.
        $project = if ($env:COMPOSE_PROJECT_NAME) { $env:COMPOSE_PROJECT_NAME } else { 'atlas' }
        $old = & docker volume ls -q --filter "name=^${project}_postgres-data$"
        if ($old) {
            throw "Volume ${project}_postgres-data exists but .env is missing. Restore your .env, or delete the data with scripts\cleanup.ps1 -Volumes -Yes."
        }
    }
    $lines = Get-Content -LiteralPath (Join-Path $AtlasRoot '.env.example') | ForEach-Object {
        if ($_ -match '^([A-Z_]+)=__GENERATE__$') { "$($Matches[1])=$(New-Secret)" } else { $_ }
    }
    # UTF-8 without BOM, so Docker Compose and Linux tools read it correctly.
    [System.IO.File]::WriteAllText($envPath, (($lines -join "`n") + "`n"), (New-Object System.Text.UTF8Encoding $false))
    Write-Host 'Created .env with new random secrets.'
}
if ($EnvOnly) { return }

Invoke-Compose build
Invoke-Compose up -d --wait
Invoke-Compose ps
Write-Host "`nATLAS is running. Ports are set in .env (defaults: UI 8080, API docs 8000/docs, MinIO console 9001)."
