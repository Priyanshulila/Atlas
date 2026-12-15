# Replace the current database with a backup and re-upload its objects.
param(
    [Parameter(Mandatory = $true)][string]$File,
    [switch]$Yes
)
$source = (Resolve-Path -LiteralPath $File).ProviderPath  # before common.ps1 changes directory
. "$PSScriptRoot\common.ps1"
if (-not $Yes) { throw 'This replaces the current database. Run again with -Yes to confirm.' }
Assert-Docker
Assert-EnvFile

$name = Split-Path -Leaf $source
$target = Join-Path (Join-Path $AtlasRoot 'backups') $name
if ($source -ne $target) { Copy-Item -LiteralPath $source -Destination $target }

Invoke-Compose build backend
try {
    Invoke-Compose stop frontend backend
    Invoke-Compose run --rm -T tools restore $name --yes
} finally {
    Invoke-Compose up -d --wait
}
