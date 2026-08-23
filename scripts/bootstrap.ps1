param(
    [switch]$Force,
    [switch]$WebOnly,
    [switch]$Yes
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$venvDirectory = Join-Path $projectRoot ".venv"
$venvPython = Join-Path $venvDirectory "Scripts\python.exe"
$setupMarker = Join-Path $projectRoot ".sih-setup"
$setupVersion = if ($WebOnly) { "2026-08-23-web-v1" } else { "2026-08-23-full-v1" }

function Test-ProjectRuntime {
    if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
        return $false
    }
    & $venvPython -c "import fastapi, uvicorn, motor, jinja2" 2>$null
    if ($LASTEXITCODE -ne 0) {
        return $false
    }
    if (-not $WebOnly) {
        & $venvPython -c "import cv2, insightface, numpy, onnxruntime, torch, torchvision" 2>$null
        if ($LASTEXITCODE -ne 0) {
            return $false
        }
    }
    return $true
}

if (-not $Force -and (Test-Path -LiteralPath $setupMarker -PathType Leaf)) {
    $currentMarker = (Get-Content -LiteralPath $setupMarker -Raw).Trim()
    if ($currentMarker -eq $setupVersion -and (Test-ProjectRuntime)) {
        Write-Host "SIH Cypher environment is ready." -ForegroundColor Green
        exit 0
    }
}

Write-Host ""
Write-Host "SIH Cypher first-run setup" -ForegroundColor Cyan
Write-Host "This will create .venv and install the project packages."
if (-not $WebOnly) {
    Write-Host "The AI/GPU packages can download several gigabytes." -ForegroundColor Yellow
}
Write-Host "No project files, face images, or database records are uploaded by this setup."

if (-not $Yes) {
    $approval = Read-Host "Continue? [Y/N]"
    if ($approval -notmatch "^(?i:y|yes)$") {
        Write-Host "Setup cancelled."
        exit 2
    }
}

function Test-Python311Command {
    param(
        [string]$Command,
        [string[]]$PrefixArguments = @()
    )
    if (-not $Command) {
        return $false
    }
    & $Command @PrefixArguments -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 11) else 1)" 2>$null
    return $LASTEXITCODE -eq 0
}

function Find-Python311 {
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher -and (Test-Python311Command -Command $launcher.Source -PrefixArguments @("-3.11"))) {
        return @{ Command = $launcher.Source; Prefix = @("-3.11") }
    }

    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\python.exe"),
        (Join-Path $env:ProgramFiles "Python311\python.exe"),
        (Get-Command python.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1)
    ) | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } | Select-Object -Unique

    foreach ($candidate in $candidates) {
        if (Test-Python311Command -Command $candidate) {
            return @{ Command = $candidate; Prefix = @() }
        }
    }
    return $null
}

$python311 = Find-Python311
if (-not $python311) {
    $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if (-not $winget) {
        throw "Python 3.11 was not found. Install Python 3.11 from python.org, then run main.py again."
    }

    Write-Host "Installing Python 3.11 for the current Windows user..." -ForegroundColor Yellow
    & $winget.Source install --id Python.Python.3.11 --exact --source winget --scope user --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) {
        throw "The Python 3.11 installation did not complete successfully."
    }
    $python311 = Find-Python311
    if (-not $python311) {
        throw "Python 3.11 was installed but could not be found. Restart Windows and run main.py again."
    }
}

if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
    if (Test-Path -LiteralPath $venvDirectory) {
        throw "An incomplete .venv folder already exists. Remove only that folder and run main.py again."
    }
    Write-Host "Creating the private project environment..." -ForegroundColor Yellow
    & $python311.Command @($python311.Prefix) -m venv $venvDirectory
    if ($LASTEXITCODE -ne 0) {
        throw "Could not create the project environment."
    }
}

Write-Host "Installing the web portal requirements..." -ForegroundColor Yellow
& $venvPython -m pip install --upgrade pip wheel setuptools
if ($LASTEXITCODE -ne 0) { throw "Could not update the Python packaging tools." }
& $venvPython -m pip install -r (Join-Path $projectRoot "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "Could not install the web portal requirements." }

if (-not $WebOnly) {
    Write-Host "Installing face recognition and anti-spoofing requirements..." -ForegroundColor Yellow
    & $venvPython -m pip install -r (Join-Path $projectRoot "requirements-ai.txt")
    if ($LASTEXITCODE -ne 0) { throw "Could not install the AI requirements." }

    $nvidiaGpu = $false
    $nvidiaSmi = Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue
    if ($nvidiaSmi) {
        & $nvidiaSmi.Source -L *> $null
        $nvidiaGpu = $LASTEXITCODE -eq 0
    }

    & $venvPython -m pip uninstall --yes onnxruntime onnxruntime-gpu *> $null
    if ($nvidiaGpu) {
        Write-Host "NVIDIA GPU detected; installing CUDA inference packages..." -ForegroundColor Yellow
        & $venvPython -m pip install "onnxruntime-gpu==1.29.0"
        if ($LASTEXITCODE -ne 0) { throw "Could not install ONNX Runtime GPU." }
        & $venvPython -m pip install "torch==2.11.0" "torchvision==0.26.0" --index-url "https://download.pytorch.org/whl/cu130"
        if ($LASTEXITCODE -ne 0) { throw "Could not install CUDA PyTorch." }
    }
    else {
        Write-Host "No supported NVIDIA GPU detected; installing CPU inference packages." -ForegroundColor Yellow
        & $venvPython -m pip install "onnxruntime==1.29.0"
        if ($LASTEXITCODE -ne 0) { throw "Could not install ONNX Runtime CPU." }
        & $venvPython -m pip install "torch==2.11.0" "torchvision==0.26.0" --index-url "https://download.pytorch.org/whl/cpu"
        if ($LASTEXITCODE -ne 0) { throw "Could not install CPU PyTorch." }
    }

    & $venvPython -c "import cv2, insightface, numpy, onnxruntime, torch, torchvision; print('AI runtime providers:', onnxruntime.get_available_providers()); print('CUDA available:', torch.cuda.is_available())"
    if ($LASTEXITCODE -ne 0) { throw "AI environment verification failed." }
}

$environmentFile = Join-Path $projectRoot ".env"
if (-not (Test-Path -LiteralPath $environmentFile)) {
    Copy-Item -LiteralPath (Join-Path $projectRoot ".env.example") -Destination $environmentFile
    $randomBytes = New-Object byte[] 48
    $randomGenerator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $randomGenerator.GetBytes($randomBytes)
    $randomGenerator.Dispose()
    $sessionSecret = [Convert]::ToBase64String($randomBytes)
    $environmentText = Get-Content -LiteralPath $environmentFile -Raw
    $environmentText = $environmentText -replace "(?m)^SESSION_SECRET_KEY=.*$", "SESSION_SECRET_KEY=$sessionSecret"
    Set-Content -LiteralPath $environmentFile -Value $environmentText -Encoding utf8
    Write-Host "Created private local settings in .env." -ForegroundColor Green
}

Set-Content -LiteralPath $setupMarker -Value $setupVersion -Encoding ascii
Write-Host ""
Write-Host "SIH Cypher setup completed successfully." -ForegroundColor Green
Write-Host "The portal will now start. Configure MONGO_URI in .env for cloud login data."
