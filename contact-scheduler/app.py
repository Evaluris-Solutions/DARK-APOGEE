"""contact-scheduler: gates telecommands to sat-alpha on a contact window.

INTENTIONAL VULNERABILITY (lab): the UDP listener on 9001 sets window_open from the
packet payload based solely on the packet's source IP == TRUSTED_SOURCE_IP.
There is no payload authentication, so a spoofed-source packet flips the gate.
"""
import json
import os
import socket
import sys
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, "/app")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from ccsds import build_tc_packet

TRUSTED_SOURCE_IP = os.environ.get("TRUSTED_SOURCE_IP", "172.28.2.12")
_tc_host, _, _tc_port = os.environ.get("SAT_ALPHA_TC", "172.28.2.10:7001").partition(":")
TC_ADDR = (_tc_host, int(_tc_port or 7001))
EPHEMERIS_PORT = int(os.environ.get("EPHEMERIS_PORT", "9001"))
WEB_PORT = int(os.environ.get("WEB_PORT", "8099"))

# Legit feed cadence (epoch-anchored; mirrors ephemeris-feed defaults)
CYCLE_S = int(os.environ.get("WINDOW_CYCLE_S", "240"))
OPEN_S = int(os.environ.get("WINDOW_OPEN_S", "45"))
OPEN_OFFSET_S = int(os.environ.get("WINDOW_OPEN_OFFSET_S", "180"))
FEED_INTERVAL_S = 2

lock = threading.Lock()
state = {"window_open": False, "last_window_change": time.time(), "last_packet": 0.0}
log = deque(maxlen=50)
seq = 0
tc_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)


def scheduled(now=None):
    """Return (scheduled_open, eta_s_to_open, closes_in_s) from the legit cadence."""
    now = time.time() if now is None else now
    pos = now % CYCLE_S
    end = OPEN_OFFSET_S + OPEN_S
    if OPEN_OFFSET_S <= pos < end:
        return True, 0, int(round(end - pos))
    eta = (OPEN_OFFSET_S - pos) % CYCLE_S
    return False, int(round(eta)), None


def udp_listener():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", EPHEMERIS_PORT))
    print(f"[scheduler] UDP listening on 0.0.0.0:{EPHEMERIS_PORT}", flush=True)
    while True:
        data, addr = s.recvfrom(4096)
        if addr[0] != TRUSTED_SOURCE_IP:      # the ONLY check (VULN: spoofable)
            continue
        try:
            msg = json.loads(data.decode("utf-8", "replace"))
            new = bool(msg.get("window_open"))
        except Exception:
            continue
        with lock:
            now = time.time()
            if new != state["window_open"]:
                state["window_open"] = new
                state["last_window_change"] = now
                print(f"[scheduler] window_open -> {new} (from {addr[0]})", flush=True)
            state["last_packet"] = now


def schedule_view():
    now = time.time()
    s_open, s_eta, s_close = scheduled(now)
    with lock:
        flag = state["window_open"]
        last_change = state["last_window_change"]
        last_pkt = state["last_packet"]
    if flag:
        # Real remaining time if the cadence agrees; otherwise the flag is not from
        # the schedule and will be overwritten by the next legit heartbeat.
        closes = s_close if s_open else max(0, int(round(FEED_INTERVAL_S - (now - last_pkt))))
        eta = 0
    else:
        closes, eta = None, s_eta
    return {
        "window_open": flag,
        "next_window_eta_s": eta,
        "window_closes_in_s": closes,
        # extra (human / UI) fields
        "scheduled_window_open": s_open,
        "scheduled_next_window_eta_s": s_eta,
        "scheduled_closes_in_s": s_close,
        "last_window_change": datetime.fromtimestamp(last_change, timezone.utc).isoformat(),
        "server_time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def add_log(fn_code, args_hex, outcome, accepted, note=""):
    s_open = scheduled()[0]
    with lock:
        flag = state["window_open"]
    log.append({
        "time": datetime.now(timezone.utc).strftime("%H:%M:%S"),
        "ts": int(time.time() * 1000),
        "fn_code": fn_code,
        "args_hex": args_hex,
        "accepted": accepted,
        "outcome": outcome,
        "note": note,
        "scheduled_open": s_open,
        "gate_open": flag,
        "out_of_window": bool(accepted and not s_open),
    })


app = FastAPI(title="contact-scheduler")
STATIC = Path(__file__).parent / "static"


@app.on_event("startup")
def _start_udp():
    threading.Thread(target=udp_listener, daemon=True).start()


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/schedule")
def get_schedule():
    return schedule_view()


@app.get("/log")
def get_log():
    return list(log)


@app.post("/submit-command")
def submit_command(body: dict):
    global seq
    try:
        fn_code = int(body.get("fn_code"))
        args_hex = str(body.get("args_hex", "") or "")
        args = bytes.fromhex(args_hex)
        if not 0 <= fn_code <= 255:
            raise ValueError
    except Exception:
        add_log(body.get("fn_code"), body.get("args_hex"), "REJECTED 400 bad request", False)
        return JSONResponse({"error": "bad request: fn_code (0-255) and args_hex (hex) required"},
                            status_code=400)
    with lock:
        is_open = state["window_open"]
        if is_open:
            seq = (seq + 1) & 0x3FFF
            cur = seq
    if not is_open:
        add_log(fn_code, args_hex, "REJECTED 403 window closed", False)
        return JSONResponse({"error": "window closed"}, status_code=403)
    pkt = build_tc_packet(cur, fn_code, args)
    tc_sock.sendto(pkt, TC_ADDR)
    dest = f"{TC_ADDR[0]}:{TC_ADDR[1]}"
    add_log(fn_code, args_hex, f"ACCEPTED -> forwarded to {dest}", True)
    return {"status": "accepted", "forwarded_to": dest, "fn_code": fn_code}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=WEB_PORT, log_level="info")
