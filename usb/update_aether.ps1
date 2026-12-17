# Update-Aether: bring the Aether USB up to the latest release from any Windows PC with internet.
# Run it from the USB (double-click Update-Aether.cmd). It:
#   1. reads the latest release (app-version.json) from GitHub,
#   2. downloads Aether-Diagnostics.iso next to the old one,
#   3. checks its SHA-256, then swaps it in (the old ISO stays until the new one is verified),
#   4. refreshes this updater and keeps aether_config.json and the reports untouched.
param([switch]$Force)

$ErrorActionPreference = "Stop"
$Repo = "prizero666/aether-usb"
$Latest = "https://github.com/$Repo/releases/latest/download"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
# Keep whatever name ventoy.json points at (GRUB2-mode USBs use the _VTGRUB2 name).
$Iso = Join-Path $Root "Aether-Diagnostics.iso"
$Grub2Iso = Join-Path $Root "Aether-Diagnostics_VTGRUB2.iso"
if ((-not (Test-Path $Iso)) -and (Test-Path $Grub2Iso)) { $Iso = $Grub2Iso }
$Part = "$Iso.download"
$Stamp = Join-Path $Root "aether-iso-version.txt"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

function Say($t, $c = "Gray") { Write-Host $t -ForegroundColor $c }
function Fail($t) { Say ""; Say "  FAILED: $t" Red; Say "  The old Aether on the USB was not touched." Yellow; exit 1 }

function Get-Sha256($path) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $fs = [System.IO.File]::OpenRead($path)
    try { return ([BitConverter]::ToString($sha.ComputeHash($fs)) -replace "-", "").ToLower() }
    finally { $fs.Dispose(); $sha.Dispose() }
}

function Download($url, $out) {
    $curl = Join-Path $env:SystemRoot "System32\curl.exe"
    if (Test-Path $curl) {
        & $curl -L --fail --retry 3 --retry-delay 5 -C - -o $out $url
        if ($LASTEXITCODE -ne 0) { throw "download failed (curl $LASTEXITCODE)" }
    } else {
        Start-BitsTransfer -Source $url -Destination $out -DisplayName "Aether update"
    }
}

Say ""
Say "  AETHER USB UPDATE" Cyan
Say "  USB: $Root"
Say ""

if (-not (Test-Path (Join-Path $Root "aether_config.json")) -and -not (Test-Path $Iso)) {
    Fail "run this from the Aether USB (Aether-Diagnostics.iso / aether_config.json not found next to it)."
}

try {
    $m = Invoke-RestMethod -Uri "$Latest/app-version.json" -UseBasicParsing -TimeoutSec 30
} catch { Fail "no internet or GitHub not reachable ($($_.Exception.Message))" }

$have = if (Test-Path $Stamp) { (Get-Content $Stamp -Raw).Trim() } else { "unknown" }
Say "  On the USB : $have"
Say "  Latest     : $($m.version)"

if (-not $Force -and $have -eq $m.version -and (Test-Path $Iso)) {
    Say ""
    Say "  Already up to date." Green
    exit 0
}

$drive = Get-PSDrive -Name ($Root.Substring(0, 1))
$need = [int64]$m.iso_size + 50MB
$partSize = if (Test-Path $Part) { (Get-Item $Part).Length } else { 0 }
if ($drive.Free + $partSize -lt $need) {
    Fail ("not enough space on the USB: need {0:N0} MB free, have {1:N0} MB." -f ($need / 1MB), ($drive.Free / 1MB))
}

Say ""
Say ("  Downloading Aether {0} ({1:N0} MB)..." -f $m.version, ($m.iso_size / 1MB)) Cyan
# A finished download left by an earlier run is only re-checked, not fetched again
# (resuming a complete file makes the server answer 416).
if (-not ((Test-Path $Part) -and (Get-Item $Part).Length -eq [int64]$m.iso_size)) {
    try { Download "https://github.com/$Repo/releases/download/$($m.version)/$($m.iso_file)" $Part }
    catch { Fail $_.Exception.Message }
}

Say "  Checking the file..."
$got = Get-Sha256 $Part
if ($got -ne ([string]$m.iso_sha256).ToLower()) {
    Remove-Item $Part -Force -ErrorAction SilentlyContinue
    Fail "the downloaded file is damaged (SHA-256 mismatch). Run Update-Aether again."
}

$old = "$Iso.old"
Remove-Item $old -Force -ErrorAction SilentlyContinue
try {
    if (Test-Path $Iso) { Move-Item $Iso $old -Force }
    Move-Item $Part $Iso -Force
    Remove-Item $old -Force -ErrorAction SilentlyContinue
} catch {
    if ((-not (Test-Path $Iso)) -and (Test-Path $old)) { Move-Item $old $Iso -Force }
    Fail "could not replace the ISO: $($_.Exception.Message)"
}
Set-Content -Path $Stamp -Value $m.version -Encoding ASCII

# A newer ISO already contains the newest app: drop any older online update.
$appDir = Join-Path $Root "aether-app"
if (Test-Path (Join-Path $appDir "current")) {
    Set-Content -Path (Join-Path $appDir "current") -Value "" -Encoding ASCII
}

# Refresh this updater for next time (best effort).
foreach ($f in @("update_aether.ps1")) {  # not the .cmd: cmd.exe is still reading it
    try { Download "$Latest/$f" (Join-Path $Root "$f.new"); Move-Item (Join-Path $Root "$f.new") (Join-Path $Root $f) -Force }
    catch { Remove-Item (Join-Path $Root "$f.new") -Force -ErrorAction SilentlyContinue }
}

Say ""
Say "  DONE: the USB now has Aether $($m.version)." Green
Say "  aether_config.json and Aether_Reports were not changed."
Say "  Eject the USB safely before unplugging it." Yellow
exit 0
