# Signs a built executable with an Authenticode certificate.
# Without a certificate the project publishes an unsigned installer.
param(
    [Parameter(Mandatory = $true)][string]$Path,
    [string]$CertificatePath = $env:ZAPRET_SIGN_PFX,
    [string]$Password = $env:ZAPRET_SIGN_PASSWORD,
    [string]$TimestampUrl = 'http://timestamp.digicert.com'
)

$ErrorActionPreference = 'Stop'

if (-not (Test-Path -LiteralPath $Path)) {
    throw "File not found: $Path"
}
if (-not $CertificatePath -or -not (Test-Path -LiteralPath $CertificatePath)) {
    throw @'
No code-signing certificate was provided.
Set ZAPRET_SIGN_PFX to a PFX file and ZAPRET_SIGN_PASSWORD to its password.
'@
}

$signtool = (Get-Command signtool.exe -ErrorAction SilentlyContinue).Source
if (-not $signtool) {
    $roots = @(
        "${env:ProgramFiles(x86)}\Windows Kits\10\bin",
        "$env:ProgramFiles\Windows Kits\10\bin"
    )
    $signtool = Get-ChildItem -Path $roots -Filter signtool.exe -Recurse -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -match '\\x64\\' } |
        Sort-Object FullName -Descending |
        Select-Object -First 1 -ExpandProperty FullName
}
if (-not $signtool) {
    throw 'signtool.exe was not found. Install the Windows SDK signing tools.'
}

$arguments = @('sign', '/fd', 'SHA256', '/f', $CertificatePath)
if ($Password) {
    $arguments += @('/p', $Password)
}
$arguments += @(
    '/tr', $TimestampUrl,
    '/td', 'SHA256',
    '/d', 'Zapret Monitor',
    $Path
)

& $signtool @arguments
if ($LASTEXITCODE -ne 0) {
    throw "signtool failed with exit code $LASTEXITCODE"
}

& $signtool verify /pa /v $Path
if ($LASTEXITCODE -ne 0) {
    throw 'Signature verification failed.'
}

Write-Host "Signed: $Path"
