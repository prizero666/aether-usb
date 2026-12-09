[ -f ~/.bashrc ] && . ~/.bashrc

# tty1 is the Aether kiosk.  Any other tty is a normal root shell.
# Boot with "aether.nokiosk" on the kernel line to get a plain shell instead.
if [ -z "${DISPLAY:-}" ] && [ "$(tty)" = "/dev/tty1" ] && ! grep -qw aether.nokiosk /proc/cmdline; then
    # Not exec: if X fails we stay here and show why, instead of a black
    # screen that restarts startx forever.
    startx -- -nolisten tcp -br >/tmp/startx.log 2>&1
    rc=$?
    /usr/local/sbin/aether-blackbox startx_exit "rc=$rc" "xorg_errors=$(grep -c '(EE)' /var/log/Xorg.0.log /root/.local/share/xorg/Xorg.0.log 2>/dev/null | awk -F: '{s+=$2} END {print s+0}')" >/dev/null 2>&1 || true
    /usr/local/sbin/aether-collect-logs once >/dev/null 2>&1 || true
    setterm -cursor on 2>/dev/null || true
    clear
    echo
    echo "  AETHER: the screen program stopped (code $rc)."
    echo "  Logs were copied to the USB folder aether-logs (open it from Windows)."
    echo
    echo "  --- last X errors ---"
    grep -h "(EE)" /var/log/Xorg.0.log /root/.local/share/xorg/Xorg.0.log 2>/dev/null | tail -n 8
    echo "  --- last app lines ---"
    tail -n 8 /tmp/aether-ui.log 2>/dev/null
    echo
    echo "  Type  startx  to try again, or  reboot."
fi
