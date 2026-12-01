# DARK APOGEE — Build Contract (shared source of truth)

All containers MUST conform to this file. The foundation (`shared/`, `satellite/`,
`docker-compose.yml`) is already built and validated. Do not edit anything outside your
assigned directory. **The Docker daemon is NOT running in this environment — never run
`docker build`/`docker compose up`. Validate Python with `python3 -m py_compile` only.**

Conventions to copy from `/Users/evaluris/Downloads/ORBITAL-EXPLOIT` (MIT, the lab this
extends): Dockerfile shape, FastAPI+uvicorn style, solution-doc tone, noVNC/XFCE attacker.

## Networks / IPs / ports (authoritative — from docker-compose.yml)

| Container | IP(s) | Host port | Notes |
|---|---|---|---|
| attacker | edge 172.28.0.10 | 6080/tcp | Kali noVNC; NET_RAW/NET_ADMIN |
| ops-portal | edge 172.28.0.20 | 8090/tcp | Flask ticketing (IDOR) |
| ovpn-gateway | edge 172.28.0.30, groundnet 172.28.1.1 | 1194/udp | OpenVPN server |
| jump-host | groundnet 172.28.1.10, satnet 172.28.2.5 | none | sshd pivot |
| sat-alpha | satnet 172.28.2.10 | none | plaintext TM, TC 7001 |
| contact-scheduler | satnet 172.28.2.11 | none | web 8099, UDP 9001 |
| ephemeris-feed | satnet 172.28.2.12 | none | UDP source for scheduler |
| ground-relay | satnet 172.28.2.20, relay-bravo-net 172.28.3.1, relay-charlie-net 172.28.4.1 | none | API 8088 |
| sat-bravo | relay-bravo-net 172.28.3.10 | none | encrypted |
| sat-charlie | relay-charlie-net 172.28.4.10 | none | encrypted |
| fleet-ops | satnet 172.28.2.30 | 8080/tcp | dashboard |

Gateways are `.254` on groundnet/satnet/relay nets (so container `.1` addresses are free),
`.1` on edge. Satellites use TM `7000/udp`, TC `7001/udp` internally.

## Credentials / secrets

- jump-host SSH: user `ops_svc`, password `Apogee#2027!` (password auth ENABLED for this user).
- ops-admin ticket owner account in ops-portal owns **ticket 1000** (attachment = `notes.txt`,
  plain text, whose body names a second plain-text attachment `groundnet-access.ovpn` at
  `/tickets/1000/attachment/groundnet-access.ovpn` — no zip anywhere in this chain).
- Fleet key passphrase: `R3lay-Trust-2024` (baked into all 3 sats). Derived AES-128 key =
  `2e73da74d46488973118a08f689d7624` (PBKDF2-HMAC-SHA256, salt `DARKAPOGEE-SALT`, 100000 iters,
  16 bytes). key_id shown in dashboard = `FW-2024-R1` (identical across all 3 sats — the tell).

## Shared protocol/crypto modules (already built in `shared/`)

Import with `sys.path.insert(0,"/app")` after `COPY shared/ /app/`:
```python
from ccsds import build_tc_packet, parse_tc_packet, parse_tm_hk, parse_tm_pos, parse_tm_att, \
                  parse_primary_header, verify_packet, annotate_packet, sat_from_apid, apid_stream, \
                  TC_SWITCH_POWER, TC_SET_MODE, TC_RESET, TC_MEMORY_DUMP, TC_DISABLE_SAFE_MODE, MODE_NAMES
from firmware.crypto import derive_key, encrypt_payload, decrypt_payload
from orbital import fetch_tle, propagate_now, predict_groundtrack, FLEET, FALLBACK_TLE
```
- APID bases: alpha 0x100, bravo 0x200, charlie 0x300. Stream = base + (1 HK, 2 POS, 3 ATT).
  `sat_from_apid(apid) -> ("alpha"|"bravo"|"charlie", "HK"|"POS"|"ATT")`.
- **Encrypted envelope (bravo/charlie TM & TC):** the WHOLE CCSDS packet is AES-128-CBC
  encrypted (null IV, PKCS7) as one blob: `encrypt_payload(key, pkt)`. Receiver:
  `dec = decrypt_payload(key, raw); if verify_packet(dec): parse...`.
- alpha TM is plaintext; alpha TC accepts plaintext, unauthenticated.

## ground-relay `GET /status` JSON (port 8088) — fleet-ops polls this every ~2s

```json
{
  "relay": "ground-relay",
  "compromised": false,
  "routes": [
    {"name": "bravo",   "network": "relay-bravo-net",   "reachable": false},
    {"name": "charlie", "network": "relay-charlie-net", "reachable": false}
  ]
}
```
`compromised`/`reachable` flip to `true` once `/opt/relay/sync.sh` is modified from its shipped
baseline (the privesc). Before that, both `reachable=false`. `/status` is UNAUTHENTICATED.
`/diagnostics/ping` (POST `{"host":"..."}`) shells out unsanitized (the injection point).

## contact-scheduler (web 8099, UDP 9001) — fleet-ops reverse-proxies /scheduler/

- `GET /schedule` → `{"window_open": bool, "next_window_eta_s": int, "window_closes_in_s": int|null}`
- `POST /submit-command` JSON `{"fn_code":int,"args_hex":str}` → forwards to sat-alpha TC
  (172.28.2.10:7001) ONLY if `window_open`, else HTTP 403 `{"error":"window closed"}`.
- Trusts UDP packets on 9001 whose SOURCE IP == 172.28.2.12 (ephemeris-feed) with NO payload
  auth. Payload JSON: `{"window_open": bool, "ts": <unix ms>}`.
- Standalone page (served on 8099): live countdown + a running, timestamped log of every
  `/submit-command` with outcome (ACCEPTED+forwarded / 403 window closed).

## fleet-ops expectations

FastAPI + websocket (push ~1/s). Holds `FLEET_KEY_PASSPHRASE` to decrypt relayed bravo/charlie
TM. Views: fleet map (3 ground tracks via sgp4), per-sat consoles (animated telemetry charts),
Key Provisioning panel (all rows key_id `FW-2024-R1`), relay-topology panel (greyed until relay
`/status.compromised`), contact-window light (from /schedule), live event-log ring buffer.
