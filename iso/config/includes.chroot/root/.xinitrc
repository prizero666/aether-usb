#!/bin/sh
# Aether kiosk X session.
xset s off
xset -dpms
xset s noblank
xset -b
xsetroot -solid '#0B1220'
exec openbox-session
