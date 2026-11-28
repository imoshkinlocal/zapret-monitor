$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$iconDir = Join-Path $root 'assets'
$iconPath = Join-Path $iconDir 'app.ico'
New-Item -ItemType Directory -Path $iconDir -Force | Out-Null

# --- application icon ------------------------------------------------------
if (-not (Test-Path $iconPath)) {
    Add-Type -AssemblyName System.Drawing

    $size = 256
    $bmp = New-Object System.Drawing.Bitmap($size, $size)
    $graphics = [System.Drawing.Graphics]::FromImage($bmp)
    $graphics.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $graphics.Clear([System.Drawing.Color]::Transparent)

    $rounded = New-Object System.Drawing.Drawing2D.GraphicsPath
    $radius = 52
    $diameter = $radius * 2
    $rounded.AddArc(0, 0, $diameter, $diameter, 180, 90)
    $rounded.AddArc($size - $diameter, 0, $diameter, $diameter, 270, 90)
    $rounded.AddArc($size - $diameter, $size - $diameter, $diameter, $diameter, 0, 90)
    $rounded.AddArc(0, $size - $diameter, $diameter, $diameter, 90, 90)
    $rounded.CloseFigure()
    $background = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 28, 31, 38))
    $graphics.FillPath($background, $rounded)

    $green = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 46, 204, 113))
    $graphics.FillEllipse($green, 48, 48, 160, 160)

    $font = [System.Drawing.Font]::new('Segoe UI', 118, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
    $format = New-Object System.Drawing.StringFormat
    $format.Alignment = [System.Drawing.StringAlignment]::Center
    $format.LineAlignment = [System.Drawing.StringAlignment]::Center
    $rect = [System.Drawing.RectangleF]::new(0, 16, $size, ($size - 16))
    $graphics.DrawString('Z', $font, [System.Drawing.Brushes]::White, $rect, $format)
    $graphics.Dispose()

    $handle = $bmp.GetHicon()
    $icon = [System.Drawing.Icon]::FromHandle($handle)
    $stream = [System.IO.File]::Create($iconPath)
    $icon.Save($stream)
    $stream.Close()
    $bmp.Dispose()
    Write-Host "Icon created: $iconPath"
}

# --- desktop shortcut ------------------------------------------------------
$python = (Get-Command python -ErrorAction Stop).Source
$pythonw = Join-Path (Split-Path -Parent $python) 'pythonw.exe'
if (-not (Test-Path $pythonw)) { $pythonw = $python }

$desktop = [Environment]::GetFolderPath('Desktop')
$lnkPath = Join-Path $desktop 'Zapret Monitor.lnk'

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($lnkPath)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = '"' + (Join-Path $root 'app.py') + '"'
$shortcut.WorkingDirectory = $root
$shortcut.IconLocation = $iconPath
$shortcut.Description = 'Zapret Monitor - DPI bypass tracker'
$shortcut.WindowStyle = 1
$shortcut.Save()

Write-Host "Shortcut created: $lnkPath"
