<#
.SYNOPSIS
  Create the PRIZERO / Aether intake USB with Ventoy + Aether ISO + Windows ISO.

.DESCRIPTION
  This script:
    1. Downloads Ventoy (Windows) if needed.
    2. Finds the Aether-Diagnostics.iso (or downloads it from -AetherIsoUrl).
    3. Erases the selected USB and installs Ventoy (MBR + Secure Boot support).
    4. Copies Aether, Windows, ventoy.json and autounattend.xml to the USB.
    5. Ejects the USB.

  Run it from an elevated PowerShell:
    powershell -ExecutionPolicy Bypass -File .\make_usb.ps1

  Examples:
    .\make_usb.ps1 -WindowsIso "D:\ISO\Win11_23H2_English_x64.iso"
    .\make_usb.ps1 -AetherIso ".\dist\Aether-Diagnostics.iso" -WindowsIso "D:\Win11.iso"
    .\make_usb.ps1 -AetherIsoUrl "https://github.com/.../Aether-Diagnostics.iso" -WindowsIso "D:\Win11.iso"

.NOTES
  ERASES THE SELECTED USB COMPLETELY. Double-check the disk number.
#>
[CmdletBinding()]
param(
    [string]$AetherIso = "",
    [string]$WindowsIso = "",
    [string]$AetherIsoUrl = "",
    [int]$DiskNumber = -1,
    [switch]$WithoutWindows,
    [switch]$NoConfirm,
    [switch]$CopyOnly   # Ventoy is already on the USB: copy the files only, erase nothing
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

function Write-Step($Text) { Write-Host "`n==> $Text" -ForegroundColor Cyan }
function Write-Ok($Text)   { Write-Host "  [OK] $Text" -ForegroundColor Green }
function Write-Warn2($Text){ Write-Host "  [!]  $Text" -ForegroundColor Yellow }
function Write-Bad($Text)  { Write-Host "  [X]  $Text" -ForegroundColor Red }

function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $p = New-Object Security.Principal.WindowsPrincipal($id)
    return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not (Test-Admin)) {
    Write-Host "Elevating to Administrator..." -ForegroundColor Yellow
    # -NoExit: the elevated window stays open, so an error is never lost.
    $argList = @("-NoExit", "-ExecutionPolicy", "Bypass", "-NoProfile", "-File", "`"$PSCommandPath`"")
    foreach ($k in $PSBoundParameters.Keys) {
        $v = $PSBoundParameters[$k]
        if ($v -is [switch]) { if ($v) { $argList += "-$k" } }
        else { $argList += @("-$k", "`"$v`"") }
    }
    Start-Process -FilePath "powershell.exe" -ArgumentList $argList -Verb RunAs
    exit
}

$Root = Split-Path -Parent $PSScriptRoot
$Dist = Join-Path $Root "dist"
$Temp = Join-Path $env:TEMP "aether-usb-build"
New-Item -ItemType Directory -Force -Path $Temp, $Dist | Out-Null

# ---------------------------------------------------------------- locate ISOs
Write-Step "Locating the Aether ISO"
$candidates = @()
if ($AetherIso) { $candidates += $AetherIso }
$candidates += @(
    (Join-Path $Dist "Aether-Diagnostics.iso"),
    (Join-Path $Root "iso\Aether-Diagnostics.iso"),
    (Join-Path $Root "Aether-Diagnostics.iso")
)
foreach ($c in $candidates) {
    if ($c -and (Test-Path $c)) { $AetherIso = (Resolve-Path $c).Path; break }
}
if (-not $AetherIso -and $AetherIsoUrl) {
    Write-Host "  Downloading Aether ISO..." -ForegroundColor Yellow
    $AetherIso = Join-Path $Dist "Aether-Diagnostics.iso"
    Invoke-WebRequest -Uri $AetherIsoUrl -OutFile $AetherIso -UseBasicParsing
}
if (-not $AetherIso -or -not (Test-Path $AetherIso)) {
    Write-Bad "Aether-Diagnostics.iso was not found."
    Write-Host @"
  Put the ISO here:  $Dist\Aether-Diagnostics.iso
  Or pass:           -AetherIso "C:\path\Aether-Diagnostics.iso"
  Or pass:           -AetherIsoUrl "https://.../Aether-Diagnostics.iso"

  If you do not have the ISO yet, build it with the GitHub Actions workflow
  in .github/workflows/build-iso.yml, or on Ubuntu with: cd iso; sudo ./build.sh
"@ -ForegroundColor Gray
    exit 1
}
Write-Ok "Aether: $AetherIso  ($([math]::Round((Get-Item $AetherIso).Length/1GB,2)) GB)"

if (-not $WithoutWindows) {
    Write-Step "Locating the Windows ISO"
    $winCandidates = @()
    if ($WindowsIso) { $winCandidates += $WindowsIso }
    if (Test-Path $Dist) {
        $winCandidates += (Get-ChildItem $Dist -Filter *.iso -File |
                          Where-Object { $_.Name -notmatch 'Aether' } |
                          Sort-Object Length -Descending | ForEach-Object { $_.FullName })
    }
    foreach ($c in $winCandidates) {
        if ($c -and (Test-Path $c)) { $WindowsIso = (Resolve-Path $c).Path; break }
    }
    if (-not $WindowsIso -or -not (Test-Path $WindowsIso)) {
        Write-Bad "Windows ISO was not found."
        Write-Host "  Put a Windows 10/11 x64 ISO in: $Dist" -ForegroundColor Gray
        Write-Host "  Or pass: -WindowsIso `"D:\ISO\Win11.iso`"" -ForegroundColor Gray
        Write-Host "  Download Windows 11 officially from microsoft.com (do not use pirated ISOs)." -ForegroundColor Gray
        exit 1
    }
    $winItem = Get-Item $WindowsIso
    if ($winItem.Length -lt 3GB) {
        Write-Warn2 "This Windows ISO is only $([math]::Round($winItem.Length/1GB,2)) GB; it may be incomplete."
    }
    Write-Ok "Windows: $WindowsIso  ($([math]::Round($winItem.Length/1GB,2)) GB)"
}

if (-not $CopyOnly) {
# ---------------------------------------------------------------- Ventoy
Write-Step "Preparing Ventoy"
$ventoyExe = Get-ChildItem $Temp -Recurse -Filter "Ventoy2Disk.exe" -ErrorAction SilentlyContinue |
             Select-Object -First 1
if (-not $ventoyExe) {
    $zip = Join-Path $Temp "ventoy-windows.zip"
    Write-Host "  Downloading the latest Ventoy release..." -ForegroundColor Yellow
    $headers = @{ "User-Agent" = "Aether-USB-Builder" }
    $release = Invoke-RestMethod -Uri "https://api.github.com/repos/ventoy/Ventoy/releases/latest" -Headers $headers
    $asset = $release.assets | Where-Object { $_.name -match "windows\.zip$" } | Select-Object -First 1
    if (-not $asset) { $asset = $release.assets | Where-Object { $_.name -match "\.zip$" } | Select-Object -First 1 }
    if (-not $asset) { throw "Could not find the Ventoy Windows zip in the latest release." }
    Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $zip -UseBasicParsing
    Expand-Archive -Path $zip -DestinationPath $Temp -Force
    $ventoyExe = Get-ChildItem $Temp -Recurse -Filter "Ventoy2Disk.exe" -ErrorAction SilentlyContinue |
                 Select-Object -First 1
}
if (-not $ventoyExe) { throw "Ventoy2Disk.exe not found after download." }
Write-Ok "Ventoy: $($ventoyExe.FullName)"

# ---------------------------------------------------------------- choose USB
Write-Step "Detecting USB disks"
$disks = Get-Disk | Where-Object { $_.BusType -eq "USB" -and -not $_.IsBoot -and -not $_.IsSystem } |
         Sort-Object Number
if (-not $disks) {
    Write-Bad "No USB disk found. Plug the USB stick and run again."
    exit 1
}
Write-Host ""
Write-Host ("  {0,-4} {1,-10} {2,-28} {3,10}  {4}" -f "No.", "Size", "Model", "Bus", "Serial") -ForegroundColor Gray
foreach ($d in $disks) {
    $size = "{0:N1} GB" -f ($d.Size / 1GB)
    Write-Host ("  {0,-4} {1,-10} {2,-28} {3,10}  {4}" -f $d.Number, $size, $d.FriendlyName, $d.BusType, $d.SerialNumber)
}

$targetDisk = $null
if ($DiskNumber -ge 0) {
    $targetDisk = $disks | Where-Object { $_.Number -eq $DiskNumber }
    if (-not $targetDisk) { Write-Bad "Disk $DiskNumber is not a removable USB disk."; exit 1 }
} else {
    $choice = Read-Host "`n  Enter the disk NUMBER to erase"
    if (-not $choice) { exit 1 }
    $targetDisk = $disks | Where-Object { $_.Number -eq [int]$choice }
    if (-not $targetDisk) { Write-Bad "Invalid disk number."; exit 1 }
}

$sizeGB = [math]::Round($targetDisk.Size / 1GB, 1)
Write-Host ""
Write-Host "  SELECTED: Disk $($targetDisk.Number) · $($targetDisk.FriendlyName) · $sizeGB GB" -ForegroundColor Yellow
if ($sizeGB -lt 16) {
    Write-Warn2 "16 GB or larger is recommended (Aether ~2 GB + Windows ~6 GB)."
}
if ($sizeGB -lt 12) {
    Write-Bad "This USB is too small for both ISOs."
    exit 1
}

if (-not $NoConfirm) {
    Write-Host "`n  This will ERASE the entire USB disk." -ForegroundColor Red
    $confirm = Read-Host "  Type ERASE to continue"
    if ($confirm -ne "ERASE") { Write-Host "Cancelled."; exit 0 }
}

# ---------------------------------------------------------------- install Ventoy
Write-Step "Installing Ventoy (this erases the USB)"
$work = Split-Path -Parent $ventoyExe.FullName
Push-Location $work
try {
    Remove-Item (Join-Path $work "cli_done.txt") -Force -ErrorAction SilentlyContinue
    # /S = Secure Boot support: without it Ventoy will not start on laptops with
    # Secure Boot on (most Dell/HP/Lenovo).  First boot then asks to "Enroll key" once.
    $vArgs = @("VTOYCLI", "/I", "/PhyDrive:$($targetDisk.Number)", "/S")
    Write-Host "  Running: Ventoy2Disk.exe $($vArgs -join ' ')" -ForegroundColor Gray
    # Own (hidden) window: run in our console, Ventoy2Disk closed the console and the
    # script died before copying anything (seen on 9/12: empty Ventoy USB).
    $p = Start-Process -FilePath $ventoyExe.FullName -ArgumentList $vArgs -WorkingDirectory $work -Wait -PassThru -WindowStyle Hidden
    Start-Sleep -Seconds 2
    $done = Join-Path $work "cli_done.txt"
    if (Test-Path $done) {
        $code = (Get-Content $done -Raw).Trim()
        if ($code -ne "0") {
            Write-Bad "Ventoy returned failure code $code."
            $log = Join-Path $work "cli_log.txt"
            if (Test-Path $log) { Get-Content $log -Tail 40 | ForEach-Object { Write-Host "    $_" -ForegroundColor DarkGray } }
            Write-Host "  Falling back to the Ventoy GUI. Select the USB and click Install." -ForegroundColor Yellow
            Start-Process -FilePath $ventoyExe.FullName
            Read-Host "  Press Enter after Ventoy finishes"
        }
    } elseif ($p.ExitCode -ne 0) {
        Write-Bad "Ventoy did not complete (exit $($p.ExitCode)). Opening the GUI."
        Start-Process -FilePath $ventoyExe.FullName
        Read-Host "  Press Enter after Ventoy finishes"
    }
} finally {
    Pop-Location
}

# ---------------------------------------------------------------- find new volume
} else {
    Write-Step "Copy only: looking for the Ventoy USB (nothing will be erased)"
    $v0 = Get-Volume -ErrorAction SilentlyContinue | Where-Object { $_.FileSystemLabel -eq "Ventoy" -and $_.DriveLetter } | Select-Object -First 1
    if (-not $v0) { Write-Bad "No drive named Ventoy found. Plug the Ventoy USB and run again."; exit 1 }
    $targetDisk = Get-Disk -Number (Get-Partition -DriveLetter $v0.DriveLetter).DiskNumber
    Write-Ok "Ventoy USB: $($v0.DriveLetter): (disk $($targetDisk.Number))"
}

Write-Step "Waiting for the Ventoy data partition"
# Windows can take a minute to mount the new exFAT partition and give it a
# letter.  Look it up by disk number (not only by label) and assign a letter
# ourselves if Windows does not.  Nothing here may throw: a throw closes the
# window before the files are copied.
function Find-VentoyVolume([int]$Disk) {
    try {
        $v = Get-Volume -ErrorAction SilentlyContinue |
             Where-Object { $_.FileSystemLabel -eq "Ventoy" -and $_.DriveLetter } | Select-Object -First 1
        if ($v) { return $v }
        $p = Get-Partition -DiskNumber $Disk -ErrorAction SilentlyContinue |
             Where-Object { $_.Size -gt 4GB } | Sort-Object Size -Descending | Select-Object -First 1
        if ($p -and $p.DriveLetter) { return (Get-Volume -DriveLetter $p.DriveLetter -ErrorAction SilentlyContinue) }
    } catch {}
    return $null
}
$vol = $null
for ($i = 0; $i -lt 90 -and -not $vol; $i++) {
    $vol = Find-VentoyVolume $targetDisk.Number
    if ($vol) { break }
    if ($i % 10 -eq 0) {
        Write-Host "  waiting for Windows to mount the USB... ($i s)" -ForegroundColor Gray
        try { Update-HostStorageCache -ErrorAction SilentlyContinue } catch {}
    }
    if ($i -eq 20) {
        # Give the big partition a letter ourselves.
        try {
            $part = Get-Partition -DiskNumber $targetDisk.Number -ErrorAction SilentlyContinue |
                    Where-Object { $_.Size -gt 4GB } | Sort-Object Size -Descending | Select-Object -First 1
            if ($part -and -not $part.DriveLetter) {
                $letter = (68..90 | ForEach-Object { [char]$_ } | Where-Object { -not (Test-Path "$($_):") } | Select-Object -First 1)
                if ($letter) {
                    Set-Partition -DiskNumber $targetDisk.Number -PartitionNumber $part.PartitionNumber -NewDriveLetter $letter -ErrorAction SilentlyContinue
                    Write-Host "  assigned drive letter $($letter):" -ForegroundColor Gray
                }
            }
        } catch { Write-Warn2 "Could not assign a drive letter: $($_.Exception.Message)" }
    }
    Start-Sleep -Seconds 1
}
if (-not $vol) {
    Write-Bad "Could not find the Ventoy volume. Ventoy IS installed - copy the files by hand:"
    Write-Host @"
  Open This PC -> the drive named Ventoy (NOT the small VTOYEFI one), then copy:
    <USB>\Aether-Diagnostics_VTGRUB2.iso   (from dist\Aether-Diagnostics.iso - rename it)
    <USB>\aether_config.json               (from dist\ or app\)
    <USB>\Windows\<your Windows .iso>
    <USB>\ventoy\ventoy.json  and  <USB>\ventoy\autounattend-win11.xml  (from usb\)
  Then open <USB>\ventoy\ventoy.json in Notepad and replace __WINDOWS_ISO__
  with the exact Windows ISO file name. Do NOT run this script again (it erases the USB).
"@ -ForegroundColor Gray
    exit 1
}
$target = "$($vol.DriveLetter):"
Write-Ok "Ventoy volume: $target"

# ---------------------------------------------------------------- copy payload
Write-Step "Copying Aether + Windows + configuration"
New-Item -ItemType Directory -Force -Path (Join-Path $target "Windows"), (Join-Path $target "ventoy") | Out-Null
# "_VTGRUB2" in the name makes Ventoy boot it in GRUB2 mode by default: the
# normal mode hangs on some Dell laptops (Latitude 7410) right after the
# Debian menu.  Remove a copy with the old name so the menu has one entry.
$aetherName = "Aether-Diagnostics_VTGRUB2.iso"
Remove-Item (Join-Path $target "Aether-Diagnostics.iso") -Force -ErrorAction SilentlyContinue
Copy-Item $AetherIso (Join-Path $target $aetherName) -Force
Write-Ok $aetherName

$winName = ""
if (-not $WithoutWindows) {
    $winName = Split-Path $WindowsIso -Leaf
    Copy-Item $WindowsIso (Join-Path $target "Windows\$winName") -Force
    Write-Ok "Windows\$winName"
}

$ventoyJson = Get-Content (Join-Path $PSScriptRoot "ventoy.json") -Raw
$ventoyJson = $ventoyJson.Replace("__WINDOWS_ISO__", $winName)
# Ventoy does not like a UTF-8 BOM; write without BOM.
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Join-Path $target "ventoy\ventoy.json"), $ventoyJson, $utf8NoBom)
Write-Ok "ventoy\ventoy.json"

$configSource = Join-Path $Root "dist\aether_config.json"
if (-not (Test-Path $configSource)) {
    $configSource = Join-Path $Root "app\aether_config.json"
}

$edition = "Windows 11 Pro"
try {
    $cfg = Get-Content $configSource -Raw | ConvertFrom-Json
    if ($cfg.windows_edition) { $edition = [string]$cfg.windows_edition }
} catch {}
$unattend = Get-Content (Join-Path $PSScriptRoot "autounattend-win11.xml") -Raw
$unattend = $unattend.Replace("Windows 11 Pro", $edition)
[System.IO.File]::WriteAllText((Join-Path $target "ventoy\autounattend-win11.xml"), $unattend, $utf8NoBom)
Write-Ok "ventoy\autounattend-win11.xml  (edition: $edition)"

Copy-Item $configSource (Join-Path $target "aether_config.json") -Force
Write-Ok "aether_config.json  (source: $configSource)"

# Online updater: double-click Update-Aether.cmd on the USB from any Windows PC with internet.
foreach ($f in @("Update-Aether.cmd", "update_aether.ps1")) {
    $src = Join-Path $PSScriptRoot $f
    if (Test-Path $src) { Copy-Item $src (Join-Path $target $f) -Force; Write-Ok $f }
}

# Network drivers for Windows: Aether downloads the packages itself at the first online start.
$drvDir = Join-Path $target "Drivers"
New-Item -ItemType Directory -Force -Path $drvDir | Out-Null
foreach ($f in @("drivers.json", "install_drivers.ps1")) { Copy-Item (Join-Path $Root "app\$f") (Join-Path $drvDir $f) -Force }
Copy-Item (Join-Path $Root "app\Install-Drivers.cmd") (Join-Path $target "Install-Drivers.cmd") -Force
Write-Ok "Drivers\ + Install-Drivers.cmd"

$readme = Join-Path $Root "docs\README-FIRST.txt"
if (Test-Path $readme) {
    Copy-Item $readme (Join-Path $target "README-FIRST.txt") -Force
    Write-Ok "README-FIRST.txt"
}

# ---------------------------------------------------------------- eject
Write-Step "Ejecting"
Start-Sleep -Seconds 2
try {
    $shell = New-Object -ComObject Shell.Application
    $shell.Namespace(17).ParseName($target).InvokeVerb("Eject")
    Write-Ok "USB ejected."
} catch {
    Write-Warn2 "Eject failed; use the Windows Safely Remove Hardware icon."
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host " USB READY" -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
Write-Host " 1. Boot the laptop from the USB (F12/F9/F10/F8 boot menu)."
Write-Host " 2. Choose 'Aether Diagnostics' (default after 15s)."
Write-Host " 3. Run the intake, scan the QR, save the report."
Write-Host " 4. Reboot, choose the Windows ISO, then choose the"
Write-Host "    'auto install' template only if you want to WIPE the disk."
Write-Host ""
