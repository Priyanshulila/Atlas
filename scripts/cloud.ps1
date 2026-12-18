# Start, stop or inspect the local cloud emulators (Moto for AWS, fake-gcs-server for Google Cloud,
# Azurite for Azure Blob). They are off by default. Their data is kept in memory and is lost when
# they stop. Read docs/CLOUD.md first.
param(
    [Parameter(Position = 0)]
    [ValidateSet('start', 'stop', 'reset', 'logs', 'status')]
    [string]$Action = 'status'
)
. "$PSScriptRoot\common.ps1"
Assert-Docker
Assert-EnvFile

switch ($Action) {
    'start'  { Invoke-Compose --profile cloud up -d moto fake-gcs azurite; Write-Host 'Cloud emulators started.' }
    'stop'   { Invoke-Compose --profile cloud stop moto fake-gcs azurite; Write-Host 'Cloud emulators stopped.' }
    'reset'  { Invoke-Compose --profile cloud rm -sf moto fake-gcs azurite; Invoke-Compose --profile cloud up -d moto fake-gcs azurite; Write-Host 'Cloud emulators restarted with empty data.' }
    'logs'   { Invoke-Compose --profile cloud logs --tail 100 moto fake-gcs azurite }
    'status' { Invoke-Compose --profile cloud ps moto fake-gcs azurite }
}
