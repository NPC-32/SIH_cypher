param(
    [string]$HotspotIp = "192.168.137.1",
    [int]$Port = 8000
)

$ErrorActionPreference = "Stop"
$projectRoot = $PSScriptRoot
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
$certificate = Join-Path $projectRoot "certs\hotspot-camera.crt"
$privateKey = Join-Path $projectRoot "certs\hotspot-camera.key"

if (-not (Test-Path -LiteralPath $python)) {
    throw "Project Python environment not found at $python"
}
if (-not (Test-Path -LiteralPath $certificate) -or -not (Test-Path -LiteralPath $privateKey)) {
    throw "Hotspot HTTPS files are missing. Run setup_hotspot_https.ps1 first."
}

$env:APP_HOST = "0.0.0.0"
$env:APP_PORT = [string]$Port
$env:CAMERA_PUBLIC_BASE_URL = "https://$HotspotIp`:$Port"
$env:SSL_CERTFILE = $certificate
$env:SSL_KEYFILE = $privateKey
$env:COOKIE_SECURE = "true"

Set-Location -LiteralPath $projectRoot
Write-Host "Starting secure SIH hotspot server at https://$HotspotIp`:$Port" -ForegroundColor Green
& $python "main.py"
