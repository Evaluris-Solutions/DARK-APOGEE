"""Ephemeris feed: tells contact-scheduler (UDP) whether a ground-station pass is open.

Cycle is anchored to the Unix epoch so the scheduler can compute the same cadence:
every CYCLE_S seconds the window is open for OPEN_S seconds, at offset OPEN_OFFSET_S.
"""
import json
import os
import socket
import time

HOST = os.environ.get("SCHEDULER_HOST", "172.28.2.11")
PORT = int(os.environ.get("SCHEDULER_PORT", "9001"))
INTERVAL = float(os.environ.get("FEED_INTERVAL_S", "2"))
CYCLE_S = int(os.environ.get("WINDOW_CYCLE_S", "240"))
OPEN_S = int(os.environ.get("WINDOW_OPEN_S", "45"))
OPEN_OFFSET_S = int(os.environ.get("WINDOW_OPEN_OFFSET_S", "180"))


def window_open(now: float) -> bool:
    return OPEN_OFFSET_S <= (now % CYCLE_S) < OPEN_OFFSET_S + OPEN_S


def main():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    print(f"[ephemeris-feed] -> {HOST}:{PORT} every {INTERVAL}s "
          f"(open {OPEN_S}s per {CYCLE_S}s)", flush=True)
    last = None
    while True:
        now = time.time()
        state = window_open(now)
        msg = json.dumps({"window_open": state, "ts": int(now * 1000)}).encode()
        try:
            sock.sendto(msg, (HOST, PORT))
        except OSError as e:
            print(f"[ephemeris-feed] send error: {e}", flush=True)
        if state != last:
            print(f"[ephemeris-feed] window_open={state}", flush=True)
            last = state
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
