# Start, stop or inspect monitoring (Prometheus, Alertmanager, Loki, Alloy, Grafana). Off by default.
# Read docs/MONITORING.md first. `reset` deletes the collected metrics and logs.
param(
    [Parameter(Position = 0)]
    [ValidateSet('start', 'stop', 'reset', 'logs', 'status')]
    [string]$Action = 'status'
)
. "$PSScriptRoot\common.ps1"
Assert-Docker
Assert-EnvFile
$services = 'prometheus', 'alertmanager', 'loki', 'alloy', 'grafana'

switch ($Action) {
    'start'  {
        # The API only serves /metrics once it has the token, so recreate it if the setting is new.
        Invoke-Compose --profile monitoring up -d backend @services
        Write-Host 'Monitoring started. Grafana: http://127.0.0.1:3000 (user admin, password GRAFANA_ADMIN_PASSWORD in .env; port from GRAFANA_PORT).'
    }
    'stop'   { Invoke-Compose --profile monitoring stop @services; Write-Host 'Monitoring stopped (data kept).' }
    'reset'  { Invoke-Compose --profile monitoring rm -sf @services; Invoke-Compose --profile monitoring down -v 2>$null; Invoke-Compose --profile monitoring up -d @services; Write-Host 'Monitoring recreated with empty data.' }
    'logs'   { Invoke-Compose --profile monitoring logs --tail 100 @services }
    'status' { Invoke-Compose --profile monitoring ps @services }
}
