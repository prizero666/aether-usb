#!/bin/bash
# Build the Aether Diagnostics live ISO (Debian 12 bookworm + live-build).
#
# Requirements (Debian/Ubuntu):
#   sudo apt-get update
#   sudo apt-get install -y live-build debootstrap squashfs-tools xorriso \
#        isolinux syslinux-common syslinux-efi grub-pc-bin grub-efi-amd64-bin \
#        grub-efi-amd64-signed shim-signed mtools dosfstools
#
# Run as root:
#   sudo ./build.sh
#
# Result: iso/live-image-amd64.hybrid.iso
set -euo pipefail
cd "$(dirname "$0")"

# Windows checkouts can carry CRLF; live-build and apt hate it.
find . -type f \( -name '*.sh' -o -name '*.list.chroot' -o -name '*.conf' \
     -o -name '*.hook.chroot' -o -name '*.hook.binary' -o -name '*.cfg' -o -name '*.json' \) \
     -exec sed -i 's/\r$//' {} + 2>/dev/null || true

export DEBIAN_FRONTEND=noninteractive
export LC_ALL=C.UTF-8

lb clean --purge || true

# The app lives in ../app; the ISO ships a copy.  Always refresh it so an
# edit in app/ cannot be left out of the ISO.
cp -f ../app/aether_diag.py ../app/aether_hw.py ../app/aether_qr.py ../app/aether_config.json \
      ../app/aether_update.py ../app/aether_launch.py ../app/VERSION \
      ../app/aether_drivers.py ../app/aether_boot.py ../app/aether_progress.py ../app/drivers.json ../app/install_drivers.ps1 ../app/Install-Drivers.cmd \
      config/includes.chroot/opt/aether/

lb config \
  --architectures amd64 \
  --binary-images iso-hybrid \
  --distribution bookworm \
  --archive-areas "main contrib non-free non-free-firmware" \
  --bootloaders "syslinux,grub-efi" \
  --iso-application "Aether Diagnostics" \
  --iso-publisher "PRIZERO Electronics" \
  --iso-volume "AETHER" \
  --bootappend-live "boot=live components quiet loglevel=3 i915.enable_psr=0 live-config.noautologin live-config.nocomponents=locales,tzdata,keyboard-configuration,xserver-xorg,sudo,user-setup hostname=aether" \
  --linux-flavours amd64 \
  --memtest none \
  --debian-installer none \
  --apt-indices false \
  --apt-recommends false \
  --firmware-chroot false \
  --firmware-binary false

# live-build does not keep executable bits from Windows checkouts.
chmod +x config/hooks/live/*.hook.* 2>/dev/null || true
chmod +x config/includes.chroot/usr/local/sbin/* 2>/dev/null || true

lb build

ISO="$(ls -1 *.iso 2>/dev/null | head -n1 || true)"
if [ -n "$ISO" ]; then
  mv -f "$ISO" Aether-Diagnostics.iso
  sha256sum Aether-Diagnostics.iso > Aether-Diagnostics.iso.sha256
  echo
  echo "============================================================"
  echo "DONE: $(pwd)/Aether-Diagnostics.iso"
  echo "Size: $(du -h Aether-Diagnostics.iso | cut -f1)"
  echo "SHA256: $(cut -d' ' -f1 Aether-Diagnostics.iso.sha256)"
  echo "============================================================"
else
  echo "Build finished but no ISO was found." >&2
  exit 1
fi
