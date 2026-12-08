[ -f ~/.bashrc ] && . ~/.bashrc

# tty1 is the Aether kiosk.  Any other tty is a normal root shell.
if [ -z "${DISPLAY:-}" ] && [ "$(tty)" = "/dev/tty1" ]; then
    exec startx -- -nolisten tcp -br
fi
