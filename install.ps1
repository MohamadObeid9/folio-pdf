#Requires -Version 5.1
# Install Folio for the current Windows user (MSYS2 UCRT64 + GTK4 + libadwaita).
# ASCII-only on purpose: Windows PowerShell 5.1 mis-parses UTF-8 em-dashes as quotes
# when the file has no BOM (common after zip / WhatsApp transfer).
#
# Run from the Folio source tree:
#   powershell -ExecutionPolicy Bypass -File .\install.ps1
#
# Tip: copy the folder to Desktop first; do not run from inside WhatsApp's temp storage.

[CmdletBinding()]
param(
    [switch]$SkipAssoc,
    [switch]$NoStartMenu
)

$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Dest = Join-Path $env:LOCALAPPDATA "Folio"
$BinDir = Join-Path $env:LOCALAPPDATA "Folio\bin"
$StartMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
$Packages = @(
    "mingw-w64-ucrt-x86_64-gtk4",
    "mingw-w64-ucrt-x86_64-libadwaita",
    "mingw-w64-ucrt-x86_64-python",
    "mingw-w64-ucrt-x86_64-python-gobject",
    "mingw-w64-ucrt-x86_64-python-cairo",
    "mingw-w64-ucrt-x86_64-python-pymupdf",
    "mingw-w64-ucrt-x86_64-gdk-pixbuf2",
    "mingw-w64-ucrt-x86_64-adwaita-icon-theme"
)

function Write-Step([string]$msg) {
    Write-Host "==> $msg" -ForegroundColor Cyan
}

function Find-MsysRoot {
    $candidates = @(
        $env:MSYS2_ROOT,
        "C:\msys64",
        (Join-Path $env:LOCALAPPDATA "msys64"),
        "C:\tools\msys64"
    )
    foreach ($c in $candidates) {
        if ($c -and (Test-Path (Join-Path $c "ucrt64.exe"))) {
            return (Resolve-Path $c).Path
        }
    }
    return $null
}

function Install-Msys2 {
    Write-Step "MSYS2 not found - installing (this can take a few minutes)"
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget) {
        & winget install --id MSYS2.MSYS2 -e --accept-package-agreements --accept-source-agreements | Out-Host
        # -1978335189 = already installed
        if (($LASTEXITCODE -ne 0) -and ($LASTEXITCODE -ne -1978335189)) {
            throw "winget failed to install MSYS2 (exit $LASTEXITCODE)"
        }
    } else {
        $tmp = Join-Path $env:TEMP "msys2-installer.exe"
        Write-Host "Downloading MSYS2 installer..."
        Invoke-WebRequest -Uri "https://github.com/msys2/msys2-installer/releases/latest/download/msys2-x86_64-latest.exe" -OutFile $tmp
        & $tmp install --confirm-command --accept-messages --root "C:\msys64" | Out-Host
        if ($LASTEXITCODE -ne 0) {
            throw "MSYS2 installer failed (exit $LASTEXITCODE)"
        }
    }
    $root = Find-MsysRoot
    if (-not $root) {
        throw "MSYS2 installed but ucrt64.exe was not found. Open a new terminal and re-run install.ps1."
    }
    return [string]$root
}

function Invoke-MsysPacman {
    param(
        [Parameter(Mandatory = $true)][string]$MsysRoot,
        [Parameter(Mandatory = $true)][string[]]$PacmanArgs
    )
    $bash = Join-Path $MsysRoot "usr\bin\bash.exe"
    if (-not (Test-Path $bash)) {
        throw "Missing $bash"
    }
    $joined = ($PacmanArgs | ForEach-Object { $_ -replace "'", "'\''" }) -join " "
    & $bash -lc "pacman $joined" | Out-Host
    if ($LASTEXITCODE -ne 0) {
        throw "pacman failed: pacman $joined"
    }
}

function Ensure-Packages {
    param([Parameter(Mandatory = $true)][string]$MsysRoot)
    Write-Step "Updating MSYS2 package database"
    try {
        Invoke-MsysPacman -MsysRoot $MsysRoot -PacmanArgs @("-Syu", "--noconfirm")
    } catch {
        Write-Host "First pacman -Syu exited early (common after core updates); retrying..."
        Invoke-MsysPacman -MsysRoot $MsysRoot -PacmanArgs @("-Syu", "--noconfirm")
    }
    Write-Step "Installing Folio dependencies in UCRT64"
    $pkgArgs = @("-S", "--noconfirm", "--needed") + $Packages
    Invoke-MsysPacman -MsysRoot $MsysRoot -PacmanArgs $pkgArgs
}

function Test-FolioImports {
    param([Parameter(Mandatory = $true)][string]$MsysRoot)
    $python = Join-Path $MsysRoot "ucrt64\bin\python.exe"
    if (-not (Test-Path $python)) {
        throw "UCRT64 python.exe missing at $python"
    }

    $ucrtBin = Join-Path $MsysRoot "ucrt64\bin"
    $typelib = Join-Path $MsysRoot "ucrt64\lib\girepository-1.0"
    $env:PATH = $ucrtBin + ";" + $env:PATH
    $env:PYGI_DLL_PATH = $ucrtBin
    $env:GI_TYPELIB_PATH = $typelib

    # Write a tiny checker file instead of embedding Python in a PowerShell here-string.
    $check = Join-Path $env:TEMP "folio-check-deps.py"
    $py = @(
        "import gi",
        "gi.require_version('Gtk', '4.0')",
        "gi.require_version('Adw', '1')",
        "from gi.repository import Gtk, Adw",
        "import cairo",
        "try:",
        "    import pymupdf",
        "except ImportError:",
        "    import fitz",
        "print('deps-ok')"
    ) -join "`n"
    Set-Content -Path $check -Value $py -Encoding ASCII

    & $python $check | Out-Host
    if ($LASTEXITCODE -ne 0) {
        throw "Dependency check failed - GTK4 / libadwaita / PyMuPDF did not import."
    }
}

function Install-AppFiles {
    Write-Step "Installing to $Dest"
    if (Test-Path $Dest) {
        Remove-Item -Recurse -Force $Dest
    }
    New-Item -ItemType Directory -Path $Dest | Out-Null
    New-Item -ItemType Directory -Path $BinDir | Out-Null
    Copy-Item -Recurse (Join-Path $Here "folio") (Join-Path $Dest "folio")
    Copy-Item -Recurse (Join-Path $Here "data") (Join-Path $Dest "data")
    $ico = Join-Path $Here "data\icons\folio.ico"
    if (Test-Path $ico) {
        Copy-Item $ico (Join-Path $Dest "folio.ico")
    }
}

function Write-Launchers {
    param([Parameter(Mandatory = $true)][string]$MsysRoot)
    Write-Step "Writing launchers"
    $ucrt = Join-Path $MsysRoot "ucrt64"
    $pythonw = Join-Path $ucrt "bin\pythonw.exe"
    $python = Join-Path $ucrt "bin\python.exe"
    if (-not (Test-Path $pythonw)) {
        $pythonw = $python
    }

    # Keep folio.cmd as plain ASCII lines (expand paths here).
    $cmdLines = @(
        "@echo off",
        "setlocal",
        ("set `"MSYS2_ROOT=" + $MsysRoot + "`""),
        "set `"UCRT=%MSYS2_ROOT%\ucrt64`"",
        "set `"PATH=%UCRT%\bin;%PATH%`"",
        "set `"PYGI_DLL_PATH=%UCRT%\bin`"",
        "set `"GI_TYPELIB_PATH=%UCRT%\lib\girepository-1.0`"",
        "set `"XDG_DATA_DIRS=%UCRT%\share;%LOCALAPPDATA%\Folio\data`"",
        "set `"GDK_BACKEND=win32`"",
        ("`"" + $pythonw + "`" -c `"import sys; sys.path.insert(0, r'" + $Dest + "'); from folio.app import main; raise SystemExit(main())`" %*")
    )
    $cmdText = $cmdLines -join "`r`n"
    Set-Content -Path (Join-Path $BinDir "folio.cmd") -Value $cmdText -Encoding ASCII

    $cmdConsole = $cmdText.Replace($pythonw, $python)
    Set-Content -Path (Join-Path $BinDir "folio-console.cmd") -Value $cmdConsole -Encoding ASCII

    $vbsLines = @(
        "Set sh = CreateObject(`"WScript.Shell`")",
        "Set fso = CreateObject(`"Scripting.FileSystemObject`")",
        "bin = fso.GetParentFolderName(WScript.ScriptFullName)",
        "args = `"`"",
        "If WScript.Arguments.Count > 0 Then",
        "  For i = 0 To WScript.Arguments.Count - 1",
        "    a = WScript.Arguments(i)",
        "    If InStr(a, `" `") > 0 Then a = `"`"`"`" & a & `"`"`"`"",
        "    If args = `"`" Then args = a Else args = args & `" `" & a",
        "  Next",
        "End If",
        "sh.Run Chr(34) & bin & `"\folio.cmd`" & Chr(34) & `" `" & args, 0, False"
    )
    $vbsText = $vbsLines -join "`r`n"
    Set-Content -Path (Join-Path $BinDir "folio.vbs") -Value $vbsText -Encoding ASCII
}

function Add-UserPath {
    param([Parameter(Mandatory = $true)][string]$Dir)
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if (-not $userPath) {
        $userPath = ""
    }
    $parts = @($userPath -split ";" | Where-Object { $_ -and $_.Trim() -ne "" })
    if ($parts -contains $Dir) {
        return
    }
    Write-Step "Adding $Dir to your user PATH"
    $newPath = ($parts + $Dir) -join ";"
    [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
    $env:PATH = $Dir + ";" + $env:PATH
}

function New-StartMenuShortcut {
    if ($NoStartMenu) {
        return
    }
    Write-Step "Creating Start Menu shortcut"
    $lnkPath = Join-Path $StartMenu "Folio.lnk"
    $vbsPath = Join-Path $BinDir "folio.vbs"
    $wsh = New-Object -ComObject WScript.Shell
    $lnk = $wsh.CreateShortcut($lnkPath)
    $lnk.TargetPath = "wscript.exe"
    $lnk.Arguments = "`"$vbsPath`""
    $lnk.WorkingDirectory = $Dest
    $lnk.WindowStyle = 7
    $lnk.Description = "Folio PDF viewer and editor"
    $ico = Join-Path $Dest "folio.ico"
    if (Test-Path $ico) {
        $lnk.IconLocation = "$ico,0"
    }
    $lnk.Save()
}

function Register-PdfAssociation {
    if ($SkipAssoc) {
        return
    }
    Write-Step "Registering Folio as a PDF app (per-user Open with)"
    $vbs = Join-Path $BinDir "folio.vbs"
    $cmd = "wscript.exe `"$vbs`" `"%1`""
    $progId = "Folio.PDF"
    New-Item -Path "HKCU:\Software\Classes\$progId" -Force | Out-Null
    Set-ItemProperty -Path "HKCU:\Software\Classes\$progId" -Name "(default)" -Value "PDF Document"
    New-Item -Path "HKCU:\Software\Classes\$progId\DefaultIcon" -Force | Out-Null
    $ico = Join-Path $Dest "folio.ico"
    if (Test-Path $ico) {
        Set-ItemProperty -Path "HKCU:\Software\Classes\$progId\DefaultIcon" -Name "(default)" -Value "$ico,0"
    }
    New-Item -Path "HKCU:\Software\Classes\$progId\shell\open\command" -Force | Out-Null
    Set-ItemProperty -Path "HKCU:\Software\Classes\$progId\shell\open\command" -Name "(default)" -Value $cmd
    New-Item -Path "HKCU:\Software\Classes\.pdf\OpenWithProgids" -Force | Out-Null
    New-ItemProperty -Path "HKCU:\Software\Classes\.pdf\OpenWithProgids" -Name $progId -PropertyType String -Value "" -Force | Out-Null
}

# ---- main -----------------------------------------------------------------
Write-Host "Folio Windows installer" -ForegroundColor Green

# WhatsApp / browser temp folders are a bad place to install from (long paths, locked files).
if ($Here -match "WhatsAppDesktop|\\Temp\\|\\AppData\\Local\\Packages\\") {
    Write-Host ""
    Write-Host "WARNING: You are running the installer from a temporary download folder." -ForegroundColor Yellow
    Write-Host "Copy the whole folio-pdf folder to Desktop (or Documents), then run install.cmd there." -ForegroundColor Yellow
    Write-Host ""
}

$msys = Find-MsysRoot
if (-not $msys) {
    $msys = @(Install-Msys2)[-1]
} else {
    Write-Step "Using MSYS2 at $msys"
}

$msys = [string]$msys
Ensure-Packages -MsysRoot $msys
Test-FolioImports -MsysRoot $msys
Install-AppFiles
Write-Launchers -MsysRoot $msys
Add-UserPath -Dir $BinDir
New-StartMenuShortcut
Register-PdfAssociation

$folioCmd = Join-Path $BinDir "folio.cmd"
$uninstall = Join-Path $Here "uninstall.ps1"

Write-Host ""
Write-Host "Done." -ForegroundColor Green
Write-Host "  Start Menu : Folio"
Write-Host "  Command    : folio file.pdf"
Write-Host "  Install dir: $Dest"
Write-Host "Open a new terminal so PATH picks up $BinDir, or run:"
Write-Host "  $folioCmd file.pdf"
Write-Host "To uninstall:"
Write-Host "  powershell -ExecutionPolicy Bypass -File `"$uninstall`""
