# Compatibility shortcut for the original project instructions.
# The portable setup script detects NVIDIA GPU support automatically.
& (Join-Path $PSScriptRoot "scripts\bootstrap.ps1") -Force
exit $LASTEXITCODE
