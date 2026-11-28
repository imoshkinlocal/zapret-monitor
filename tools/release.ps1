# Builds a release locally: tests, installer, optional signature, checksum.
# The GitHub release itself is published by .github/workflows/release.yml
# after the tag is pushed.
param(
    [string]$Version = '',
    [switch]$SkipTests,
    [switch]$SkipBuild
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path | Split-Path -Parent
Set-Location $root
$python = (Get-Command python -ErrorAction Stop).Source

$current = & $python -c "from core import __version__; print(__version__)"
$current = $current.Trim()
if ($Version -and ($Version.TrimStart('v') -ne $current)) {
    throw "core/__init__.py has $current, but the requested version is $Version"
}
Write-Host "Version: $current"

if (-not $SkipTests) {
    Write-Host 'Running tests...'
    $env:QT_QPA_PLATFORM = 'offscreen'
    $env:PYTHONIOENCODING = 'utf-8'
    & $python -m unittest discover -s tests
    if ($LASTEXITCODE -ne 0) {
        throw 'Tests failed.'
    }
}

if (-not $SkipBuild) {
    & powershell -NoProfile -ExecutionPolicy Bypass -File installer\build.ps1
    if ($LASTEXITCODE -ne 0) {
        throw 'Build failed.'
    }
}

$setup = Join-Path $root 'dist\ZapretMonitorSetup.exe'
if (-not (Test-Path $setup)) {
    throw "Installer not found: $setup"
}

if ($env:ZAPRET_SIGN_PFX) {
    & powershell -NoProfile -ExecutionPolicy Bypass -File tools\sign.ps1 -Path $setup
    if ($LASTEXITCODE -ne 0) {
        throw 'Signing failed.'
    }
} else {
    Write-Host 'ZAPRET_SIGN_PFX is not set, so the installer stays unsigned.'
}

$hash = (Get-FileHash $setup -Algorithm SHA256).Hash
"$hash  ZapretMonitorSetup.exe" |
    Set-Content -Path (Join-Path $root 'dist\SHA256.txt') -Encoding ascii

Write-Host ''
Write-Host "Installer: $setup"
Write-Host "SHA-256:   $hash"
Write-Host ''
Write-Host 'To publish, push a tag and let the Release workflow do the rest:'
Write-Host "  git tag v$current"
Write-Host "  git push origin v$current"
