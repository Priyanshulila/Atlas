# Back up PostgreSQL and MinIO into .\backups. The API is paused for a consistent copy.
. "$PSScriptRoot\common.ps1"
Assert-Docker
Assert-EnvFile

Invoke-Compose build backend
try {
    Invoke-Compose stop frontend backend
    Invoke-Compose run --rm -T tools create
} finally {
    Invoke-Compose up -d --wait
}
