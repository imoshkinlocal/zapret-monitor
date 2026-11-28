# Builds the portable application and the single-file installer.
# Run from anywhere:  powershell -ExecutionPolicy Bypass -File installer\build.ps1
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root
$python = (Get-Command python -ErrorAction Stop).Source

Write-Host '=== 1/2: building ZapretMonitor.exe (onedir) ==='
Remove-Item 'build', 'dist', 'installer\payload' -Recurse -Force -ErrorAction SilentlyContinue
& $python -m PyInstaller --noconfirm --clean --windowed `
    --name ZapretMonitor `
    --icon 'assets\app.ico' `
    --add-data 'assets;assets' `
    'app.py'
if ($LASTEXITCODE -ne 0) { throw 'Application build failed' }

$version = (& $python -c "from core import __version__; print(__version__)").Trim()
Set-Content -Path 'dist\ZapretMonitor\version.txt' -Value $version -Encoding ascii

New-Item -ItemType Directory 'installer\payload' -Force | Out-Null
Copy-Item 'dist\ZapretMonitor\*' 'installer\payload\' -Recurse -Force
# Keep assets next to the exe too: shortcuts and the uninstaller use this path.
Copy-Item 'assets' 'dist\ZapretMonitor\assets' -Recurse -Force
Copy-Item 'assets' 'installer\payload\assets' -Recurse -Force
# MIT requires the notice to accompany distributed copies of the application.
Copy-Item 'LICENSE' 'dist\ZapretMonitor\LICENSE' -Force
Copy-Item 'LICENSE' 'installer\payload\LICENSE' -Force

Write-Host '=== 2/2: building ZapretMonitorSetup.exe (onefile) ==='
& $python -m PyInstaller --noconfirm --clean --onefile --windowed --uac-admin `
    --name ZapretMonitorSetup `
    --icon 'assets\app.ico' `
    --hidden-import certifi --collect-data certifi `
    --add-data 'installer\payload;payload' `
    'installer\installer.py'
if ($LASTEXITCODE -ne 0) { throw 'Installer build failed' }

$setup = Join-Path $root 'dist\ZapretMonitorSetup.exe'

if ($env:ZAPRET_SIGN_PFX) {
    Write-Host '=== Подпись установщика ==='
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'tools\sign.ps1') -Path $setup
    if ($LASTEXITCODE -ne 0) { throw 'Signing failed' }
} else {
    Write-Host 'Сертификат не задан, установщик остаётся без подписи.'
}

$hash = (Get-FileHash $setup -Algorithm SHA256).Hash
"$hash  ZapretMonitorSetup.exe" |
    Set-Content -Path (Join-Path $root 'dist\SHA256.txt') -Encoding ascii

Write-Host ''
Write-Host "Готово: $setup"
Write-Host "Версия: $version"
Write-Host ('Размер: {0:N1} МБ' -f ((Get-Item $setup).Length / 1MB))
Write-Host "SHA-256: $hash"
