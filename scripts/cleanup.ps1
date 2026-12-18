# Stop ATLAS. Data is kept unless -Volumes -Yes is given. Only ATLAS resources are touched.
param(
    [switch]$Volumes,
    [switch]$Images,
    [switch]$Yes
)
. "$PSScriptRoot\common.ps1"
Assert-Docker
Assert-EnvFile

if ($Volumes -and -not $Yes) {
    throw '-Volumes permanently deletes the database, Redis and MinIO data. Add -Yes to confirm.'
}
$composeArgs = @('--profile', 'tools', '--profile', 'test', '--profile', 'ci', '--profile', 'cloud', '--profile', 'k8s', '--profile', 'monitoring', 'down', '--remove-orphans')
if ($Volumes) { $composeArgs += '--volumes' }
Invoke-Compose @composeArgs

if ($Images) {
    $project = if ($env:COMPOSE_PROJECT_NAME) { $env:COMPOSE_PROJECT_NAME } else { 'atlas' }
    foreach ($suffix in 'backend', 'worker', 'frontend', 'backend-test', 'frontend-test') {
        $image = "$project-${suffix}:local"
        if (& docker image ls -q $image) { & docker image rm $image | Out-Null }
    }
}
Write-Host 'Cleanup complete. Apps that ATLAS deployed (containers named atlas-app-*) keep running; stop them with docker stop.'
