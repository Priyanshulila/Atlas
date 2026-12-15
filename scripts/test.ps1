# Run all tests in a separate, disposable Compose project. Your data is not touched.
. "$PSScriptRoot\common.ps1"
Assert-Docker
& "$PSScriptRoot\setup.ps1" -EnvOnly

$previous = $env:COMPOSE_PROJECT_NAME, $env:MINIO_CONSOLE_PORT
$env:COMPOSE_PROJECT_NAME = 'atlas-test'
$env:MINIO_CONSOLE_PORT = '0'   # any free port, so a running ATLAS is not in the way
try {
    Invoke-Compose --profile test build backend-test frontend-test
    Invoke-Compose --profile test run --rm -T frontend-test
    Invoke-Compose --profile test run --rm -T backend-test
} finally {
    Invoke-Compose --profile test down --volumes --remove-orphans
    $env:COMPOSE_PROJECT_NAME, $env:MINIO_CONSOLE_PORT = $previous
}
Write-Host 'All tests passed.'
