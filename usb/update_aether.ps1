# Update-Aether: bring the Aether USB up to the latest release from any Windows PC with internet.
# Normally not needed: Aether updates itself when a laptop booted from the USB is online.
# Run it from the USB (double-click Update-Aether.cmd). It:
#   1. reads the latest release (app-version.json) from GitHub,
#   2. downloads only the small app bundle (under 1 MB) into aether-app, like Aether itself does,
#   3. downloads the full ISO only when the release needs a newer one (min_iso), when the USB has
#      no usable ISO, or with -Full (Update-Aether.cmd -Full),
#   4. checks SHA-256 before using anything, and keeps aether_config.json and the reports untouched.
param([switch]$Full, [switch]$Force)
if ($Force) { $Full = $true }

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

# "v0.1.32" -> 32, anything else -> 0
function Num($v) { if ("$v".Trim() -match '^v?0\.1\.(\d+)$') { return [int]$Matches[1] } return 0 }

function Refresh-Self {
    # For next time, best effort. Not the .cmd: cmd.exe is still reading it.
    $f = "update_aether.ps1"
    try { Download "$Latest/$f" (Join-Path $Root "$f.new"); Move-Item (Join-Path $Root "$f.new") (Join-Path $Root $f) -Force }
    catch { Remove-Item (Join-Path $Root "$f.new") -Force -ErrorAction SilentlyContinue }
}

$isoV = if (Test-Path $Stamp) { (Get-Content $Stamp -Raw).Trim() } else { "unknown" }
$appDir = Join-Path $Root "aether-app"
$curFile = Join-Path $appDir "current"
$badFile = Join-Path $appDir "bad.txt"
$bad = @(if (Test-Path $badFile) { Get-Content $badFile | ForEach-Object { "$_".Trim() } })
$appV = if (Test-Path $curFile) { "$(Get-Content $curFile -Raw)".Trim() } else { "" }
if ($appV -and ($bad -contains $appV -or -not (Test-Path (Join-Path (Join-Path $appDir $appV) "VERSION")))) { $appV = "" }
$have = if ((Num $appV) -gt (Num $isoV)) { $appV } else { $isoV }
Say "  On the USB : $have"
Say "  Latest     : $($m.version)"

if (-not $Full -and (Num $have) -ge (Num $m.version) -and (Test-Path $Iso)) {
    Say ""
    Say "  Already up to date." Green
    exit 0
}

# The stamp and the aether-app folder only exist on USBs whose ISO can start online updates.
$small = (-not $Full) -and (Test-Path $Iso) -and
    (((Num $isoV) -gt 0 -and (Num $isoV) -ge (Num $m.min_iso)) -or ($isoV -eq "unknown" -and (Test-Path $appDir)))
if ($small) {
    if ($bad -contains $m.version) { Fail "Aether $($m.version) did not start on a laptop before, so it was skipped." }
    if ("$($m.version)" -notmatch '^v0\.1\.\d+$' -or "$($m.file)" -notmatch '^[A-Za-z0-9_.-]+$') { Fail "bad release information." }
    Say ""
    Say "  Downloading the small update $($m.version)..." Cyan
    $tgz = Join-Path $Root "aether-app.download"
    $stage = Join-Path $appDir ".$($m.version).tmp"
    $final = Join-Path $appDir $m.version
    try {
        $tar = Join-Path $env:SystemRoot "System32\tar.exe"
        if (-not (Test-Path $tar)) { throw "this Windows is too old. Boot any laptop from the USB with Wi-Fi instead: Aether updates itself" }
        Remove-Item $tgz -Force -ErrorAction SilentlyContinue
        Download "https://github.com/$Repo/releases/download/$($m.version)/$($m.file)" $tgz
        if ((Get-Sha256 $tgz) -ne ([string]$m.sha256).ToLower()) { throw "the downloaded file is damaged. Run Update-Aether again" }
        Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
        New-Item -ItemType Directory -Force -Path $stage | Out-Null
        & $tar -xzf $tgz -C $stage
        if ($LASTEXITCODE -ne 0) { throw "could not unpack the update (tar $LASTEXITCODE)" }
        foreach ($f in @("aether_diag.py", "aether_hw.py", "aether_qr.py", "VERSION")) {
            if (-not (Test-Path (Join-Path $stage $f))) { throw "the update is missing $f" }
        }
        if ((Get-Content (Join-Path $stage "VERSION") -Raw).Trim() -ne $m.version) { throw "the update has the wrong version inside" }
        Remove-Item $final -Recurse -Force -ErrorAction SilentlyContinue
        Move-Item $stage $final
        Set-Content -Path $curFile -Value $m.version -Encoding ASCII
    } catch {
        $err = $_.Exception.Message
        Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
        Remove-Item $tgz -Force -ErrorAction SilentlyContinue
        Fail $err
    }
    Remove-Item $tgz -Force -ErrorAction SilentlyContinue
    Refresh-Self
    Say ""
    Say "  DONE: Aether $($m.version) starts the next time a laptop boots from this USB." Green
    Say "  Eject the USB safely before unplugging it." Yellow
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
if (Test-Path $curFile) {
    Set-Content -Path $curFile -Value "" -Encoding ASCII
}

Refresh-Self

Say ""
Say "  DONE: the USB now has Aether $($m.version)." Green
Say "  aether_config.json and Aether_Reports were not changed."
Say "  Eject the USB safely before unplugging it." Yellow
exit 0
