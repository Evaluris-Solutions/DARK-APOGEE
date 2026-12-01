#!/bin/bash
set -e

mkdir -p /root/.local/share/tigervnc
rm -f /tmp/.X1-lock /tmp/.X11-unix/X1

# No VNC password: the desktop is only published on localhost:6080 for this lab.
# --I-KNOW-THIS-IS-INSECURE is TigerVNC's explicit opt-in for that combination.
vncserver :1 -geometry 1600x900 -depth 24 -localhost no -SecurityTypes None \
  --I-KNOW-THIS-IS-INSECURE >/root/.local/share/tigervnc/boot.log 2>&1

# Bridge the VNC session to a plain browser tab over WebSockets.
websockify --web=/usr/share/novnc/ 6080 localhost:5901 &

echo "[dark-apogee-attacker] Kali desktop ready: http://localhost:6080/vnc.html"
tail -F /root/.local/share/tigervnc/*.log
