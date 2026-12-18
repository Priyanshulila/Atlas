# Start, stop or inspect the local Kubernetes cluster (K3s in one container). It is off by default.
# The cluster runs privileged: read docs/KUBERNETES.md first. Its data is lost on `reset`.
param(
    [Parameter(Position = 0)]
    [ValidateSet('start', 'stop', 'reset', 'logs', 'status')]
    [string]$Action = 'status'
)
. "$PSScriptRoot\common.ps1"
Assert-Docker
Assert-EnvFile

switch ($Action) {
    'start'  { Invoke-Compose --profile k8s up -d k3s; Write-Host 'Kubernetes cluster starting (ready in about 30 seconds).' }
    'stop'   { Invoke-Compose --profile k8s stop k3s; Write-Host 'Kubernetes cluster stopped (its contents are kept until reset).' }
    'reset'  { Invoke-Compose --profile k8s rm -sf k3s; Invoke-Compose --profile k8s up -d k3s; Write-Host 'Kubernetes cluster recreated empty.' }
    'logs'   { Invoke-Compose --profile k8s logs --tail 100 k3s }
    'status' { Invoke-Compose --profile k8s ps k3s }
}
