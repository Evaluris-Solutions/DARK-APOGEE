<div align="center">

# DARK APOGEE

**One engagement, from an external web app to fleet-wide satellite command authority.**

[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?style=flat-square&logo=docker&logoColor=white)](https://www.docker.com/)
[![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=flat-square&logo=python&logoColor=white)](https://python.org)
[![Protocol](https://img.shields.io/badge/Protocol-CCSDS%20133.0--B--2-FF6B35?style=flat-square)](https://public.ccsds.org/Pubs/133x0b2e1.pdf)
[![Orbital](https://img.shields.io/badge/Orbital%20Model-SGP4%20%2F%20TLE-00D4AA?style=flat-square)](https://celestrak.org)
[![License](https://img.shields.io/badge/License-MIT-yellow?style=flat-square)](LICENSE)

*Breach the ground segment. Recover a reused fleet key. Forge a contact window. Everything runs on localhost.*

</div>

---

## What Is This?

DARK APOGEE is a self-contained, three-act satellite-ground-segment security lab. It is the
sequel in spirit to **[ORBITAL-EXPLOIT](https://github.com/ine-labs/ORBITAL-EXPLOIT)** and
reuses its CCSDS Space Packet Protocol layer (CCSDS 133.0-B-2) and real `sgp4`/TLE orbital
mechanics — but where Orbital Exploit was a single satellite on a single LAN, DARK APOGEE is a
**ground segment and a three-satellite fleet across six isolated networks**, run as *one*
engagement rather than three separate challenges.

The throughline: **nothing here is a buffer overflow or an exotic 0-day.** It is IDOR, leaked
secrets, command injection, cron-based privilege escalation, fleet-wide key reuse, and
source-IP trust — the same bread-and-butter technique set a real assessment or a practical
exam actually tests, applied to a ground segment instead of a generic corporate network.

Everything runs locally in Docker. No real satellites are touched.

---

## Attack Coverage

| Act | Vulnerability demonstrated | Technique set | Real-world parallel |
|---|---|---|---|
| **I — Ground Segment Breach** | External web app leaks a VPN profile + jump-host creds via **IDOR** (JWT forgery is a decoy dead-end) | IDOR, leaked secrets, weak JWT, VPN pivot | Viasat KA-SAT / AcidRain (2022) |
| **II — Constellation Key Reuse** | The weakest satellite's hardcoded firmware passphrase derives the **same AES key used fleet-wide**; reached via **command injection + cron privesc** on the one relay legged into every satellite network | Command injection, cron privesc, key reuse, firmware key extraction | Turla APT static SATCOM uplink keys (2015) |
| **III — Contact Window Hijack** | A scheduler trusts an unauthenticated ephemeris feed **by source IP alone**; spoofing it submits commands outside the real contact window | UDP source-IP spoofing, trust-boundary failure | GPS/GNSS spoofing — UT Austin yacht demo (2013) |

No single network reaches everything. **Pivoting is mandatory at every stage.**

---

## Quick Start

> **Requires:** Docker + Docker Compose, Git. Linux host recommended (the OpenVPN + raw-socket
> paths rely on `/dev/net/tun` and `NET_RAW`, which Docker Desktop on macOS/Windows virtualises).

```bash
git clone <this-repo> dark-apogee
cd dark-apogee
docker compose up -d --build
```

Then open:

| URL | What |
|---|---|
| http://localhost:8090 | **Act I** — Ground Station Operations Portal (sign up here, start the engagement) |
| http://localhost:6080/vnc.html | **Attacker** — Kali desktop in your browser (noVNC), all tools pre-installed |
| http://localhost:8080 | **fleet-ops** — the live fleet dashboard (watch each act land on screen) |

Tear down with `docker compose down`. Start the walkthrough at
**[solution/00_access_and_tools.md](solution/00_access_and_tools.md)**.

---

## Architecture

Four isolated bridge networks plus two satellite-only networks that only the relay touches.
`sat-bravo` and `sat-charlie` are **not reachable from `satnet` directly** — the only path to
them is a foothold on `ground-relay`, the single container legged into all three
satellite-adjacent networks. That is the structural point of Act II: one compromised relay
equals fleet-wide blast radius.

| Network | Subnet | Members |
|---|---|---|
| `edge` | 172.28.0.0/24 | attacker, ops-portal, ovpn-gateway (public leg) |
| `groundnet` | 172.28.1.0/24 | ovpn-gateway (tunnel leg), jump-host |
| `satnet` | 172.28.2.0/24 | jump-host, sat-alpha, contact-scheduler, ephemeris-feed, ground-relay, fleet-ops |
| `relay-bravo-net` | 172.28.3.0/24 | ground-relay, sat-bravo |
| `relay-charlie-net` | 172.28.4.0/24 | ground-relay, sat-charlie |

| Container | IP(s) | Host port | Role |
|---|---|---|---|
| `attacker` | edge 172.28.0.10 | **6080/tcp** | Kali desktop (noVNC) + full toolkit |
| `ops-portal` | edge 172.28.0.20 | **8090/tcp** | Flask ticketing portal (IDOR) |
| `ovpn-gateway` | edge 172.28.0.30 · groundnet 172.28.1.1 | **1194/udp** | OpenVPN server |
| `jump-host` | groundnet 172.28.1.10 · satnet 172.28.2.5 | — | SSH pivot into satnet |
| `sat-alpha` | satnet 172.28.2.10 | — | Legacy sat, plaintext TM, leaks key |
| `contact-scheduler` | satnet 172.28.2.11 | — | Window scheduler (web 8099, UDP 9001) |
| `ephemeris-feed` | satnet 172.28.2.12 | — | Trusted UDP feed source |
| `ground-relay` | satnet 172.28.2.20 · relay-bravo-net 172.28.3.1 · relay-charlie-net 172.28.4.1 | — | Diagnostics API (8088), fleet pivot |
| `sat-bravo` | relay-bravo-net 172.28.3.10 | — | Encrypted sat (reached via relay only) |
| `sat-charlie` | relay-charlie-net 172.28.4.10 | — | Encrypted sat (reached via relay only) |
| `fleet-ops` | satnet 172.28.2.30 | **8080/tcp** | Live fleet dashboard |

All satellites use TM downlink `7000/udp` and TC uplink `7001/udp` internally — the same CCSDS
protocol layer reused across every network.

---

## Telecommand Function Codes

The shipped `~/ccsds.py` on the attacker box builds and parses the packet bytes for you
(`build_tc`, `decode_tm`, and `build_tc_enc`/`decode_tm_enc`/`derive_key` for the encrypted
fleet nodes). You only decide which function code to send.

| Code | Command | Arguments |
|------|---------|-----------|
| `0x01` | `SWITCH_POWER` | `rail (1B)`, `state (1B: 0=OFF 1=ON)` |
| `0x02` | `SET_MODE` | `mode (1B: 0=NOMINAL 1=SAFE 2=EMERGENCY)` |
| `0x03` | `RESET` | *(none)* |
| `0x04` | `MEMORY_DUMP` | `address (4B big-endian)`, `length (2B big-endian)` |
| `0x05` | `DISABLE_SAFE_MODE` | *(none)* |

---

## Solution Manuals

Step-by-step guides with runnable commands, annotated packet dumps, and real-world context.
Start at 00.

| Guide | Topic |
|-------|-------|
| [00: Access & Tools](solution/00_access_and_tools.md) | Attacker position, access level, toolkit |
| [01: Ground Segment Breach](solution/01_ground_segment_breach.md) | Enumerate the portal, IDOR ticket 1000 |
| [02: VPN Pivot & Jump Host](solution/02_vpn_pivot_and_jump_host.md) | Connect the VPN, SSH the jump host, pivot into satnet |
| [03: Satellite Alpha Recon & Injection](solution/03_satellite_alpha_recon_and_injection.md) | Sniff plaintext TM, inject unauthenticated TC |
| [04: Key Recovery & Fleet Reuse](solution/04_key_recovery_and_fleet_reuse.md) | `MEMORY_DUMP` the passphrase, derive the fleet key |
| [05: Relay Injection & Privesc](solution/05_relay_injection_and_privesc.md) | Command injection → writable root cron → root |
| [06: Bravo & Charlie Pivot](solution/06_bravo_charlie_pivot.md) | Reach the isolated sats, command them with the reused key |
| [07: Contact Window Hijack](solution/07_contact_window_hijack.md) | Spoof the ephemeris source IP, forge the window |

A single-file version of all eight is in **[DARK-APOGEE-WALKTHROUGH.md](DARK-APOGEE-WALKTHROUGH.md)**
(regenerate it after editing any `solution/*.md` with `python3 scripts/build_walkthrough.py`).

---

## Is Any of This Real?

| Component | Real? | Details |
|-----------|-------|---------|
| CCSDS packet format | ✅ Yes | Exact byte layout per CCSDS 133.0-B-2 |
| sgp4 orbital model | ✅ Yes | Same algorithm used by NORAD and Celestrak |
| Vulnerability classes | ✅ Yes | IDOR, injection, cron privesc, key reuse, source-IP trust |
| RF transmission | ❌ No | UDP sockets replace radio antennas |
| Real satellite access | ❌ No | Completely simulated, localhost only |

---

## License

Licensed under the **MIT License** — see [LICENSE](LICENSE). Built on and compatible with the
MIT-licensed [ORBITAL-EXPLOIT](https://github.com/ine-labs/ORBITAL-EXPLOIT) protocol layer.

---

## Legal Notice

> This tool is for **educational and authorized security research** purposes only.
> All simulations run entirely on localhost. No real satellite systems are accessed,
> interfered with, or monitored. Unauthorized interference with spacecraft is illegal under
> 18 U.S.C. § 1030 (CFAA), 47 U.S.C. § 333, and equivalent laws worldwide.
