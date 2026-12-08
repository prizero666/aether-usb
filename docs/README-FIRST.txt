============================================================
 AETHER DIAGNOSTICS  ·  PRIZERO LAPTOP INTAKE
============================================================

1. BOOT THE LAPTOP FROM THIS USB
   - HP: F9 | Dell: F12 | Lenovo: F12/F8 | Asus: Esc/F8
   - Choose the USB / "UEFI: USB" entry.
   - If Secure Boot blocks Ventoy: choose "Enroll key" once.

2. IN THE VENTOY MENU
   1) Aether Diagnostics  -> runs automatically after 15 seconds.
   2) Install Windows    -> choose "Boot with template" ONLY if you
                            want to WIPE the internal disk.

3. AFTER THE INTAKE
   - Scan the QR code with a phone / intake page.
   - Reports are saved on this USB in: Aether_Reports\
   - The Windows key (if present) is in the report, NOT in the QR.

4. CONNECT TO YOUR SYSTEM
   - Open aether_config.json in Notepad (this USB root).
   - Set api_url, api_token, upload_enabled=true, qr_base_url.
   - See README_AR.md in the project for the PHP endpoint.

5. WINDOWS DEFAULT LOGIN (auto-install)
   User:     PRIZERO
   Password: PZ_Intake_2026!
   CHANGE IT after the first login.

WARNING: The Windows template erases the first internal disk.
Back up important data before using it.

Windows ISO: use a genuine Microsoft ISO only. No cracked/pirated copies.
Activate with the laptop's BIOS OEM key when present (Aether reports it).

============================================================
