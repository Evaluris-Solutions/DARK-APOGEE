"""
DARK APOGEE — fleet-ops dashboard (FastAPI + WebSocket)

Observer-only mission control for the three-satellite fleet:
  * map positions/ground tracks are propagated locally from TLEs (sgp4) — never depends on TM
  * UDP/7000 TM receiver: alpha = plaintext CCSDS, bravo/charlie = AES-128-CBC blobs that only
    arrive once the ground-relay is compromised and forwards them here
  * polls ground-relay /status and contact-scheduler /schedule
  * derives a live event log purely from observed state deltas
  * reverse-proxies the contact-scheduler standalone page under /scheduler/
"""
import sys
sys.path.insert(0, "/app")

import asyncio
import json
import os
import time
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Set

import httpx
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.responses import FileResponse, Response, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sgp4.api import Satrec

from ccsds import (
    parse_primary_header, parse_tm_hk, parse_tm_pos, parse_tm_att,
    verify_packet, sat_from_apid, MODE_NAMES,
)
from firmware.crypto import decrypt_payload, derive_key
from orbital import fetch_tle, propagate_now, predict_groundtrack, FLEET

# ── Config ────────────────────────────────────────────────────────
RELAY_STATUS_URL = os.environ.get("RELAY_STATUS_URL", "http://172.28.2.20:8088").rstrip("/")
SCHEDULER_URL = os.environ.get("SCHEDULER_URL", "http://172.28.2.11:8099").rstrip("/")
TM_PORT = int(os.environ.get("TM_PORT", "7000"))
FLEET_KEY_PASSPHRASE = os.environ.get("FLEET_KEY_PASSPHRASE", "R3lay-Trust-2024")

LIVE_TIMEOUT_S = 8.0
EVENT_RING = 60
SOC_LEVELS = (75, 50, 25, 10)
STATIC_DIR = Path(__file__).parent / "static"

SATS = list(FLEET.keys())          # alpha, bravo, charlie
KEY_ID = "FW-2024-R1"              # identical on all three — the tell

# ── State ─────────────────────────────────────────────────────────
satrecs: dict = {}
tle_data: dict = {}
tracks: dict = {}
ws_clients: Set[WebSocket] = set()
events: deque = deque(maxlen=EVENT_RING)
event_id = 0
fleet_key: bytes = b""
http: httpx.AsyncClient | None = None


def _blank_sat(name):
    return {
        "name": name, "norad": FLEET[name]["norad"], "color": FLEET[name]["color"],
        "lat": 0.0, "lon": 0.0, "alt": 0.0, "speed": 0.0,
        "hk": None,              # latest parsed HK from TM
        "att": None,
        "last_tm": 0.0,          # wall-clock of last valid TM
        "tm_source": None,       # "plaintext" | "encrypted"
        "tm_count": 0,
        "was_live": False,
        "soc_band": None,
        "rails": None,
        "mode": None,
    }


sats = {n: _blank_sat(n) for n in SATS}
relay = {"api_ok": False, "compromised": False,
         "routes": {"bravo": {"network": "relay-bravo-net", "reachable": False},
                    "charlie": {"network": "relay-charlie-net", "reachable": False}},
         "seen": False}
window = {"open": None, "eta": None, "closes_in": None, "api_ok": False, "scheduled_open": None}


def now_iso():
    return datetime.now(timezone.utc).strftime("%H:%M:%S")


# ── Websocket helpers ─────────────────────────────────────────────
async def broadcast(msg: dict):
    if not ws_clients:
        return
    data = json.dumps(msg)
    dead = set()
    for ws in list(ws_clients):
        try:
            await ws.send_text(data)
        except Exception:
            dead.add(ws)
    ws_clients.difference_update(dead)


def add_event(sat: str, kind: str, detail: str):
    """Append to the ring buffer and push immediately to all clients."""
    global event_id
    event_id += 1
    ev = {"id": event_id, "ts": now_iso(), "epoch": time.time(),
          "sat": sat, "kind": kind, "detail": detail}
    events.append(ev)
    print(f"[EVENT] {ev['ts']} {sat} {kind} {detail}", flush=True)
    try:
        asyncio.get_running_loop().create_task(broadcast({"type": "event", "event": ev}))
    except RuntimeError:
        pass


# ── Telemetry ingest ──────────────────────────────────────────────
def _is_live(s, t=None):
    t = t or time.time()
    return s["last_tm"] > 0 and (t - s["last_tm"]) < LIVE_TIMEOUT_S


def _ingest(sat: str, stream: str, pkt: bytes, source: str):
    s = sats[sat]
    t = time.time()
    first = s["last_tm"] == 0
    s["last_tm"] = t
    s["tm_source"] = source
    s["tm_count"] += 1
    if not s["was_live"]:
        s["was_live"] = True
        if first:
            add_event(sat, "link", f"{sat} telemetry ONLINE ({source.upper()} TM)")
        else:
            add_event(sat, "link", f"{sat} telemetry link RESTORED")

    if stream == "HK":
        d = parse_tm_hk(pkt)
        hk = {k: d[k] for k in ("mode", "mode_name", "battery_soc", "battery_voltage",
                                "temperature", "bus_voltage", "bus_current",
                                "in_sunlight", "power_rails", "solar_power")}
        s["hk"] = hk
        # mode delta
        if s["mode"] is not None and s["mode"] != hk["mode"]:
            add_event(sat, "mode", f"mode {MODE_NAMES.get(s['mode'], s['mode'])} -> {hk['mode_name']}")
        s["mode"] = hk["mode"]
        # rail deltas
        if s["rails"] is not None:
            for i, (old, new) in enumerate(zip(s["rails"], hk["power_rails"])):
                if old != new:
                    add_event(sat, "power", f"power rail {i} switched {'ON' if new else 'OFF'}")
        s["rails"] = list(hk["power_rails"])
        # SOC threshold crossings
        soc = hk["battery_soc"]
        band = sum(1 for lv in SOC_LEVELS if soc < lv)   # 0..4, higher = worse
        if s["soc_band"] is not None and band != s["soc_band"]:
            if band > s["soc_band"]:
                lv = SOC_LEVELS[band - 1]
                add_event(sat, "battery", f"battery SOC fell below {lv}% (now {soc}%)")
            else:
                lv = SOC_LEVELS[band]
                add_event(sat, "battery", f"battery SOC recovered above {lv}% (now {soc}%)")
        s["soc_band"] = band
    elif stream == "ATT":
        d = parse_tm_att(pkt)
        s["att"] = {k: d[k] for k in ("roll", "pitch", "yaw")}
    # POS TM is accepted as a liveness signal; the map uses TLE propagation instead.


def handle_datagram(raw: bytes):
    """Plaintext first (alpha); otherwise try the fleet-key envelope (bravo/charlie)."""
    pkt, source = None, None
    try:
        if verify_packet(raw):
            pkt, source = raw, "plaintext"
    except Exception:
        pass
    if pkt is None and fleet_key and len(raw) >= 16 and len(raw) % 16 == 0:
        try:
            dec = decrypt_payload(fleet_key, raw)
            if dec and verify_packet(dec):
                pkt, source = dec, "encrypted"
        except Exception:
            return
    if pkt is None:
        return
    try:
        hdr = parse_primary_header(pkt)
        sat, stream = sat_from_apid(hdr["apid"])
        if not sat or not stream or sat not in sats:
            return
        _ingest(sat, stream, pkt, source)
    except Exception as e:
        print(f"[TM] parse error: {e}", flush=True)


class TMProtocol(asyncio.DatagramProtocol):
    def datagram_received(self, data, addr):
        handle_datagram(data)


# ── Background tasks ──────────────────────────────────────────────
async def position_loop():
    """Local sgp4 propagation of all 3 sats; also drives the 1 Hz state push."""
    last_track = 0.0
    while True:
        t = time.time()
        for name in SATS:
            rec = satrecs.get(name)
            if not rec:
                continue
            p = propagate_now(rec)
            if p:
                s = sats[name]
                s["lat"], s["lon"], s["alt"] = round(p[0], 4), round(p[1], 4), round(p[2], 1)
                s["speed"] = round((p[3] ** 2 + p[4] ** 2 + p[5] ** 2) ** 0.5, 3)
        if t - last_track > 120:
            last_track = t
            for name in SATS:
                if satrecs.get(name):
                    tracks[name] = predict_groundtrack(satrecs[name], minutes=95, step_s=30)
            await broadcast({"type": "tracks", "tracks": tracks})

        # live/offline transitions
        for name, s in sats.items():
            live = _is_live(s, t)
            if s["was_live"] and not live:
                s["was_live"] = False
                add_event(name, "link", f"{name} telemetry LOST (no TM > {int(LIVE_TIMEOUT_S)}s)")

        await broadcast(snapshot())
        await asyncio.sleep(1.0)


def snapshot() -> dict:
    t = time.time()
    out = {}
    for name, s in sats.items():
        live = _is_live(s, t)
        out[name] = {
            "name": name, "norad": s["norad"], "color": s["color"],
            "lat": s["lat"], "lon": s["lon"], "alt": s["alt"], "speed": s["speed"],
            "live": live,
            "tm_source": s["tm_source"],
            "tm_age": round(t - s["last_tm"], 1) if s["last_tm"] else None,
            "tm_count": s["tm_count"],
            "hk": s["hk"] if live else (s["hk"] if s["hk"] else None),
            "att": s["att"],
        }
    return {
        "type": "state",
        "utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "t": t,
        "sats": out,
        "relay": relay_view(),
        "window": dict(window),
        "keys": keys_view(),
    }


def relay_view():
    return {
        "api_ok": relay["api_ok"],
        "compromised": relay["compromised"],
        "routes": [{"name": n, **r} for n, r in relay["routes"].items()],
    }


def keys_view():
    return [{"sat": n, "norad": FLEET[n]["norad"], "key_id": KEY_ID,
             "alg": "AES-128-CBC", "kdf": "PBKDF2-SHA256",
             "envelope": "plaintext" if n == "alpha" else "encrypted"} for n in SATS]


async def relay_poll_loop():
    while True:
        try:
            r = await http.get(f"{RELAY_STATUS_URL}/status", timeout=3.0)
            j = r.json()
            comp = bool(j.get("compromised"))
            if not relay["api_ok"] and relay["seen"]:
                add_event("relay", "link", "ground-relay status API back online")
            relay["api_ok"] = True
            if relay["seen"] and comp != relay["compromised"]:
                if comp:
                    add_event("relay", "compromise",
                              "ground-relay COMPROMISED — sync.sh modified, relay-bravo/charlie routes opening")
                else:
                    add_event("relay", "compromise", "ground-relay integrity restored")
            elif comp and not relay["seen"]:
                add_event("relay", "compromise", "ground-relay observed in COMPROMISED state")
            relay["compromised"] = comp
            for rt in j.get("routes", []):
                n = rt.get("name")
                if n in relay["routes"]:
                    new = bool(rt.get("reachable"))
                    if relay["seen"] and relay["routes"][n]["reachable"] != new:
                        add_event(n, "route",
                                  f"relay route to sat-{n} {'REACHABLE' if new else 'unreachable'}")
                    relay["routes"][n]["reachable"] = new
                    relay["routes"][n]["network"] = rt.get("network", relay["routes"][n]["network"])
            relay["seen"] = True
        except Exception:
            if relay["api_ok"]:
                add_event("relay", "link", "ground-relay status API unreachable")
            relay["api_ok"] = False
        await asyncio.sleep(2.0)


async def schedule_poll_loop():
    while True:
        try:
            r = await http.get(f"{SCHEDULER_URL}/schedule", timeout=2.0)
            j = r.json()
            new = bool(j.get("window_open"))
            sched = j.get("scheduled_window_open")
            if window["open"] is not None and new != window["open"]:
                extra = ""
                if sched is not None and new != bool(sched):
                    extra = "  [OFF-SCHEDULE: gate state does not match ephemeris cadence]"
                add_event("scheduler", "window",
                          f"contact window {'OPENED' if new else 'CLOSED'}{extra}")
            window.update(open=new, eta=j.get("next_window_eta_s"),
                          closes_in=j.get("window_closes_in_s"),
                          scheduled_open=sched, api_ok=True)
        except Exception:
            window["api_ok"] = False
        await asyncio.sleep(1.0)


def _load_tles_blocking():
    for name, cfg in FLEET.items():
        l1, l2 = fetch_tle(cfg["norad"])
        satrecs[name] = Satrec.twoline2rv(l1, l2)
        tle_data[name] = [l1, l2]
        tracks[name] = predict_groundtrack(satrecs[name], minutes=95, step_s=30)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global http, fleet_key
    http = httpx.AsyncClient(follow_redirects=False)
    loop = asyncio.get_running_loop()
    # TLE fetch + key derivation are blocking/CPU — do them off-loop
    fleet_key = await loop.run_in_executor(None, derive_key, FLEET_KEY_PASSPHRASE)
    await loop.run_in_executor(None, _load_tles_blocking)
    await loop.create_datagram_endpoint(TMProtocol, local_addr=("0.0.0.0", TM_PORT))
    print(f"[fleet-ops] TM receiver on UDP :{TM_PORT}", flush=True)
    add_event("fleet", "system", "fleet-ops online — 3 TLEs loaded, monitoring")
    tasks = [asyncio.create_task(f()) for f in
             (position_loop, relay_poll_loop, schedule_poll_loop)]
    yield
    for t in tasks:
        t.cancel()
    await http.aclose()


app = FastAPI(lifespan=lifespan, title="fleet-ops")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def root():
    return FileResponse(STATIC_DIR / "index.html")


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    ws_clients.add(ws)
    try:
        await ws.send_text(json.dumps({
            "type": "init",
            "fleet": {n: {"norad": FLEET[n]["norad"], "color": FLEET[n]["color"]} for n in SATS},
            "tle": tle_data,
            "tracks": tracks,
            "events": list(events),
            "keys": keys_view(),
        }))
        await ws.send_text(json.dumps(snapshot()))
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        ws_clients.discard(ws)


@app.get("/api/state")
async def api_state():
    return snapshot()


@app.get("/api/events")
async def api_events():
    return list(events)


# ── Contact-scheduler reverse proxy (GET only) ────────────────────
@app.get("/scheduler")
async def scheduler_redirect():
    return RedirectResponse("/scheduler/")


@app.get("/scheduler/{path:path}")
async def scheduler_proxy(path: str, request: Request):
    url = f"{SCHEDULER_URL}/{path}"
    try:
        r = await http.get(url, params=dict(request.query_params), timeout=4.0)
    except Exception as e:
        return Response(f"scheduler unreachable: {e}", status_code=502, media_type="text/plain")
    return Response(content=r.content, status_code=r.status_code,
                    media_type=r.headers.get("content-type"),
                    headers={"Cache-Control": "no-store"})


# convenience: the scheduler page may be written with absolute paths
@app.get("/schedule")
async def schedule_passthrough():
    return await scheduler_proxy("schedule", _EmptyReq())


@app.get("/log")
async def log_passthrough():
    return await scheduler_proxy("log", _EmptyReq())


class _EmptyReq:
    query_params: dict = {}
