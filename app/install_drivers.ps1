<#
  PRIZERO driver helper (runs from the Aether USB in Windows).
    1. Network cards that have NO driver get the official one from <USB>\Drivers.
    2. With internet: the rest comes from Windows Update (no BIOS/firmware).
  A device that already works is never touched by step 1.
  -FromSetup: called by Windows setup at the first logon (step 1 only).
#>
param([switch]$FromSetup)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Here = $PSScriptRoot
$Usb = Split-Path -Parent $Here
$script:Log = @()

function Say($t, $c = "Gray") { Write-Host "  $t" -ForegroundColor $c; $script:Log += "$t" }

function Test-Admin {
    $p = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

# Code 28 = Windows has no driver for this device.
function Get-Missing {
    return @(Get-CimInstance Win32_PnPEntity -Filter "ConfigManagerErrorCode = 28")
}

function Get-BaseIds($dev) {
    $ids = @()
    foreach ($h in @($dev.HardwareID) + @($dev.DeviceID)) {
        if ("$h" -match '^(PCI\\VEN_[0-9A-F]{4}&DEV_[0-9A-F]{4}|USB\\VID_[0-9A-F]{4}&PID_[0-9A-F]{4})') { $ids += $Matches[1].ToUpper() }
    }
    return @($ids | Select-Object -Unique)
}

function Install-FromUsb {
    $listFile = Join-Path $Here "drivers.json"
    if (-not (Test-Path $listFile)) { Say "No driver list on the USB." Yellow; return }
    $list = (Get-Content $listFile -Raw | ConvertFrom-Json).packages
    $ids = @(Get-Missing | ForEach-Object { Get-BaseIds $_ })
    $want = @($list | Where-Object { $p = $_; @($ids | Where-Object { $p.ids -contains $_ }).Count -gt 0 })
    if ($want.Count -eq 0) { Say "Network cards: nothing missing that the USB can fix." Green; return }
    foreach ($p in $want) {
        $cab = Join-Path $Here $p.file
        if (-not (Test-Path $cab)) { Say "$($p.label): not on the USB yet. Boot any laptop from the USB with Wi-Fi once." Yellow; continue }
        if ((Get-FileHash $cab -Algorithm SHA256).Hash -ne $p.sha256) { Say "$($p.label): file is damaged, skipped." Red; continue }
        $dir = Join-Path ([IO.Path]::GetTempPath()) ("pz-drv-" + $p.name)
        try {
            Remove-Item $dir -Recurse -Force -ErrorAction SilentlyContinue
            New-Item -ItemType Directory -Force -Path $dir | Out-Null
            Say "Installing: $($p.label) $($p.version)" Cyan
            & expand.exe "-F:*" $cab $dir | Out-Null
            if ($LASTEXITCODE -ne 0) { throw "could not unpack (code $LASTEXITCODE)" }
            & pnputil.exe /add-driver (Join-Path $dir "*.inf") /subdirs /install | Out-Null
            # 0 = installed, 259 = no better match, 3010 = restart needed
            if (@(0, 259, 3010) -notcontains $LASTEXITCODE) { throw "Windows refused it (code $LASTEXITCODE)" }
        } catch { Say "$($p.label): $($_.Exception.Message)" Red }
        finally { Remove-Item $dir -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

function Test-Online {
    try { return ((Invoke-WebRequest "http://www.msftconnecttest.com/connecttest.txt" -UseBasicParsing -TimeoutSec 8).Content -match "Microsoft") }
    catch { return $false }
}

function Install-FromWindowsUpdate {
    Say "Asking Windows Update for drivers (can take a few minutes)..." Cyan
    $session = New-Object -ComObject Microsoft.Update.Session
    $searcher = $session.CreateUpdateSearcher()
    $searcher.ServerSelection = 2
    $found = $searcher.Search("IsInstalled=0 and Type='Driver' and IsHidden=0")
    $n = 0
    foreach ($u in $found.Updates) {
        if ("$($u.DriverClass)" -match 'firmware' -or "$($u.Title)" -match 'firmware|bios') { Say "Skipped (firmware): $($u.Title)" DarkGray; continue }
        $n++
        try {
            $one = New-Object -ComObject Microsoft.Update.UpdateColl
            if (-not $u.EulaAccepted) { $u.AcceptEula() }
            [void]$one.Add($u)
            $d = $session.CreateUpdateDownloader(); $d.Updates = $one; [void]$d.Download()
            $i = $session.CreateUpdateInstaller(); $i.Updates = $one
            $r = $i.Install()
            if ($r.ResultCode -eq 2) { Say "OK: $($u.Title)" Green } else { Say "Not installed (result $($r.ResultCode)): $($u.Title)" Yellow }
        } catch { Say "Not installed: $($u.Title) - $($_.Exception.Message)" Yellow }
    }
    if ($n -eq 0) { Say "Windows Update has no more drivers for this laptop." Green }
}

if (-not (Test-Admin)) {
    Start-Process powershell.exe -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    exit 0
}

Write-Host "`n  PRIZERO - laptop drivers`n" -ForegroundColor White
try {
    $before = @(Get-Missing).Count
    Say "Devices without a driver: $before"
    Install-FromUsb
    if (-not $FromSetup) {
        if (Test-Online) { Install-FromWindowsUpdate }
        else { Say "No internet. Connect to Wi-Fi, then run Install-Drivers again for the rest." Yellow }
    }
    $left = @(Get-Missing)
    if ($left.Count -eq 0) { Say "DONE - every device has a driver." Green }
    else {
        Say "Still without a driver: $($left.Count)" Yellow
        foreach ($d in $left) { Say "  - $($d.Name) [$($d.DeviceID)]" Yellow }
        if ($FromSetup) { Say "Connect to Wi-Fi, then open Install-Drivers on the USB for the rest." Yellow }
    }
} catch { Say "FAILED: $($_.Exception.Message)" Red }

try {
    $rep = Join-Path $Usb "Aether_Reports"
    if (Test-Path $rep) {
        $cs = Get-CimInstance Win32_ComputerSystem; $sn = (Get-CimInstance Win32_BIOS).SerialNumber
        Add-Content (Join-Path $rep "drivers_log.txt") (@("== $(Get-Date -Format 'yyyy-MM-dd HH:mm') | $($cs.Manufacturer) $($cs.Model) | $sn") + $script:Log)
    }
} catch {}

if (-not $FromSetup) { Read-Host "`n  Press Enter to close" | Out-Null }
