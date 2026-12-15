# Start, stop or inspect the build worker. It is off by default because it uses the Docker
# socket, which is as powerful as root on this computer. Read docs/CICD.md before starting it.
param(
    [Parameter(Position = 0)]
    [ValidateSet('start', 'stop', 'logs', 'status')]
    [string]$Action = 'status'
)
. "$PSScriptRoot\common.ps1"
Assert-Docker
Assert-EnvFile

switch ($Action) {
    'start' { Invoke-Compose --profile ci up -d --build worker; Write-Host 'Build worker started.' }
    'stop'  { Invoke-Compose --profile ci stop worker; Write-Host 'Build worker stopped.' }
    'logs'  { Invoke-Compose --profile ci logs --tail 100 worker }
    'status' { Invoke-Compose --profile ci ps worker }
}
