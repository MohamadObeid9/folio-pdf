#Requires -Version 5.1
<#
.SYNOPSIS
  Remove the per-user Folio install created by install.ps1.

.DESCRIPTION
  Deletes %LOCALAPPDATA%\Folio, the Start Menu shortcut, the user-PATH entry,
  and the per-user PDF ProgID. Leaves MSYS2 and its packages in place.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$Dest = Join-Path $env:LOCALAPPDATA "Folio"
$BinDir = Join-Path $Dest "bin"
$StartMenuLnk = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Folio.lnk"
$ProgId = "Folio.PDF"

Write-Host "==> Removing Folio files" -ForegroundColor Cyan
if (Test-Path $StartMenuLnk) { Remove-Item -Force $StartMenuLnk }
if (Test-Path $Dest) { Remove-Item -Recurse -Force $Dest }

$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ($userPath) {
    $parts = $userPath -split ";" | Where-Object { $_ -and $_.Trim() -ne "" -and $_.TrimEnd("\") -ne $BinDir.TrimEnd("\") -and $_.TrimEnd("\") -ne $Dest.TrimEnd("\") }
    [Environment]::SetEnvironmentVariable("Path", ($parts -join ";"), "User")
}

foreach ($key in @(
        "HKCU:\Software\Classes\$ProgId",
        "HKCU:\Software\Classes\.pdf\OpenWithProgids"
    )) {
    if (Test-Path $key) {
        if ($key -like "*OpenWithProgids") {
            if (Get-ItemProperty -Path $key -Name $ProgId -ErrorAction SilentlyContinue) {
                Remove-ItemProperty -Path $key -Name $ProgId -ErrorAction SilentlyContinue
            }
        } else {
            Remove-Item -Recurse -Force $key
        }
    }
}

Write-Host "Done. MSYS2 was left installed (other apps may use it)." -ForegroundColor Green
