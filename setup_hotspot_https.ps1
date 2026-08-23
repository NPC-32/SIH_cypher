param(
    [string]$HotspotIp = "192.168.137.1",
    [int]$ValidDays = 30,
    [switch]$InstallLaptopTrust,
    [switch]$OpenFirewall
)

$ErrorActionPreference = "Stop"
$projectRoot = $PSScriptRoot
$certDirectory = Join-Path $projectRoot "certs"
$opensslCandidates = @(
    @(
        (Get-Command openssl.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1),
        "C:\Program Files\Git\usr\bin\openssl.exe"
    ) | Where-Object { $_ -and (Test-Path -LiteralPath $_) }
)

if (-not $opensslCandidates) {
    throw "OpenSSL was not found. Install Git for Windows or OpenSSL first."
}

$openssl = $opensslCandidates[0]
New-Item -ItemType Directory -Path $certDirectory -Force | Out-Null

$caKey = Join-Path $certDirectory "hotspot-camera-ca.key"
$caCertificate = Join-Path $certDirectory "hotspot-camera-ca.crt"
$phoneCertificate = Join-Path $certDirectory "hotspot-camera-ca.cer"
$serverKey = Join-Path $certDirectory "hotspot-camera.key"
$serverRequest = Join-Path $certDirectory "hotspot-camera.csr"
$serverCertificate = Join-Path $certDirectory "hotspot-camera.crt"
$extensionFile = Join-Path $certDirectory "hotspot-camera-extensions.cnf"

$extensions = @"
[server_extensions]
basicConstraints = CA:FALSE
keyUsage = digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = @alternate_names

[alternate_names]
DNS.1 = localhost
IP.1 = 127.0.0.1
IP.2 = $HotspotIp
"@
Set-Content -LiteralPath $extensionFile -Value $extensions -Encoding ascii

& $openssl genrsa -out $caKey 3072
if ($LASTEXITCODE -ne 0) { throw "Could not create the local camera CA key." }
& $openssl req -x509 -new -sha256 -key $caKey -days $ValidDays -out $caCertificate -subj "/CN=SIH Hotspot Camera Local CA" -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign"
if ($LASTEXITCODE -ne 0) { throw "Could not create the local camera CA certificate." }

& $openssl genrsa -out $serverKey 2048
if ($LASTEXITCODE -ne 0) { throw "Could not create the hotspot server key." }
& $openssl req -new -key $serverKey -out $serverRequest -subj "/CN=$HotspotIp"
if ($LASTEXITCODE -ne 0) { throw "Could not create the hotspot server request." }
& $openssl x509 -req -in $serverRequest -CA $caCertificate -CAkey $caKey -CAcreateserial -out $serverCertificate -days $ValidDays -sha256 -extfile $extensionFile -extensions server_extensions
if ($LASTEXITCODE -ne 0) { throw "Could not sign the hotspot server certificate." }
& $openssl x509 -in $caCertificate -outform der -out $phoneCertificate
if ($LASTEXITCODE -ne 0) { throw "Could not export the phone trust certificate." }

Remove-Item -LiteralPath $serverRequest -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $extensionFile -Force -ErrorAction SilentlyContinue

if ($InstallLaptopTrust) {
    Import-Certificate -FilePath $phoneCertificate -CertStoreLocation "Cert:\CurrentUser\Root" | Out-Null
}

if ($OpenFirewall) {
    $ruleName = "SIH Hotspot Camera HTTPS"
    if (-not (Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue)) {
        New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8000 -RemoteAddress LocalSubnet -Profile Any | Out-Null
    }
}

Write-Host "Hotspot HTTPS files created successfully." -ForegroundColor Green
Write-Host "Laptop hotspot URL: https://$HotspotIp`:8000"
Write-Host "Install this CA certificate on both camera phones: $phoneCertificate"
Write-Host "Then start the server with: .\start_hotspot_server.ps1 -HotspotIp $HotspotIp"
