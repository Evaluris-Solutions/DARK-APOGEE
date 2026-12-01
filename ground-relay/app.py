"""
ground-relay — DARK APOGEE Act II pivot / fleet blast-radius node.

This one container is legged into all three satellite-adjacent networks:
  satnet 172.28.2.20, relay-bravo-net 172.28.3.1, relay-charlie-net 172.28.4.1.
That is the structural lesson of Act II: one compromised relay == fleet-wide reach,
because bravo and charlie are reachable from nowhere else.

It exposes a small diagnostics API on :8088 (runs UNPRIVILEGED as relaysvc):

  GET  /status            — unauthenticated health/route info (fleet-ops polls it)
  POST /diagnostics/ping  — VULN: unsanitised shell-out (command injection point)

Privilege escalation (handled by the OS, not this file): /opt/relay/sync.sh is
world-writable and run as root every minute by cron. A low-priv shell obtained via
the ping injection overwrites it and gets root within 60s.

Compromise detection: a monitor thread hashes /opt/relay/sync.sh; the ONLY way to
change that root-cron script is the privesc, so when the hash leaves its shipped
baseline we flip `compromised=True`, report bravo/charlie reachable, and begin
forwarding their (still-encrypted) telemetry to the fleet-ops dashboard so the
relay-topology panel lights up live at the moment root is obtained.
"""
import hashlib
import os
import socket
import subprocess
import threading
import time

from flask import Flask, request, jsonify

app = Flask(__name__)

SYNC_PATH   = "/opt/relay/sync.sh"
FLEET_OPS   = ("172.28.2.30", 7000)     # dashboard TM sink on satnet
BRAVO_SRC   = "172.28.3.10"
CHARLIE_SRC = "172.28.4.10"
TM_PORT     = 7000

# ── Shared compromise state ───────────────────────────────────────
_state_lock = threading.Lock()
_compromised = False


def _set_compromised(val: bool):
    global _compromised
    with _state_lock:
        _compromised = val


def _is_compromised() -> bool:
    with _state_lock:
        return _compromised


# ── /status — unauthenticated ────────────────────────────────────
@app.get("/status")
def status():
    comp = _is_compromised()
    return jsonify({
        "relay": "ground-relay",
        "compromised": comp,
        "routes": [
            {"name": "bravo",   "network": "relay-bravo-net",   "reachable": comp},
            {"name": "charlie", "network": "relay-charlie-net", "reachable": comp},
        ],
    })


# ── /diagnostics/ping — VULNERABILITY: unsanitised shell-out ─────
@app.post("/diagnostics/ping")
def diagnostics_ping():
    """Operator convenience: ping a host to check a route. The host value is
    concatenated straight into a shell command with no sanitisation at all, so
    `127.0.0.1; <anything>` runs <anything> as this process's user (relaysvc).
    This is the intended command-injection teaching point — keep it exactly this naive."""
    data = request.get_json(silent=True) or {}
    host = data.get("host", "")
    try:
        proc = subprocess.run(
            f"ping -c 1 {host}",
            shell=True, capture_output=True, text=True, timeout=15,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired:
        out = "ping: command timed out"
    return jsonify({"host": host, "output": out})


# ── Compromise monitor ────────────────────────────────────────────
def _sha256(path: str):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def compromise_monitor():
    """Watch the root-cron script. Shipped baseline hash is captured once at startup;
    any change means it was tampered with (the privesc), so flip compromised=True."""
    baseline = _sha256(SYNC_PATH)
    print(f"[relay] sync.sh baseline sha256={baseline}")
    while True:
        cur = _sha256(SYNC_PATH)
        if baseline is not None and cur is not None and cur != baseline:
            if not _is_compromised():
                print("[relay] sync.sh MODIFIED — relay compromised; opening fleet routes.")
                _set_compromised(True)
        time.sleep(3)


# ── Bravo/Charlie telemetry forwarder ─────────────────────────────
def tm_forwarder():
    """Receive bravo/charlie encrypted TM (broadcast on the relay nets) and, ONLY
    once compromised, unicast the raw blobs onward to fleet-ops on satnet. The relay
    has no key and never decrypts — it just bridges, which is exactly the access a
    rooted operator on this box now has."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind(("0.0.0.0", TM_PORT))
    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    print(f"[relay] TM forwarder listening :{TM_PORT} (bridges bravo/charlie → fleet-ops once compromised)")
    while True:
        try:
            raw, src = sock.recvfrom(8192)
        except OSError:
            time.sleep(0.2)
            continue
        # Only bridge the two isolated satellites; ignore alpha's satnet broadcast
        # (fleet-ops already receives alpha directly) and everything else.
        if src[0] not in (BRAVO_SRC, CHARLIE_SRC):
            continue
        if not _is_compromised():
            continue
        try:
            out.sendto(raw, FLEET_OPS)
        except OSError as e:
            print(f"[relay] forward error: {e}")


def main():
    threading.Thread(target=compromise_monitor, daemon=True).start()
    threading.Thread(target=tm_forwarder, daemon=True).start()
    port = int(os.environ.get("API_PORT", "8088"))
    print(f"[relay] diagnostics API on :{port} (unprivileged)")
    app.run(host="0.0.0.0", port=port, threaded=True)


if __name__ == "__main__":
    main()
