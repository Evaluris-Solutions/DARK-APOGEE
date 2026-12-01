# 00: Access & Tools

> Read this before any other guide. It sets your starting position, your access level, and the
> toolkit you drive the whole engagement from.

## Objective

Understand where the attacker sits at the start of DARK APOGEE, what is and is not reachable
from there, and how to use the Kali attack box.

---

## Your starting position

You begin as an **external, unauthenticated internet user**. The only lab host you can reach is
the public edge:

| Reachable at start | From |
|---|---|
| `ops-portal` — http://localhost:8090 | your browser / the Kali box on `edge` |
| `ovpn-gateway` — UDP `localhost:1194` | after you have a VPN profile |

Everything else — `groundnet`, `satnet`, the satellites, the relay, the scheduler — is behind
networks you cannot route to yet. **Pivoting is the whole engagement.** Each act hands you the
access the next one needs:

```
edge  ──(Act I: IDOR → VPN profile + creds)──▶  groundnet
groundnet ──(Act II: SSH jump-host)──────────▶  satnet
satnet ──(Act II: relay injection + privesc)─▶  relay-bravo-net / relay-charlie-net
```

---

## The attacker machine

The `attacker` container is a full **Kali Linux** host on the `edge` network
(`172.28.0.10`), with a real XFCE desktop in your browser over noVNC — no local tooling needed:

```
http://localhost:6080/vnc.html
```

Open a terminal there (Applications → Terminal, or `xfce4-terminal`). Everything in the
walkthrough runs from this box unless a guide says otherwise.

### Installed toolkit

Recon / web: `nmap`, `gobuster`, `ffuf`, `whatweb`, `sqlmap`, `hydra`, `jwt_tool`,
`burpsuite` (Community, on the desktop). Capture: `wireshark`, `tcpdump`, `tshark`,
`python3-scapy`. Crypto: `python3-pycryptodome`, `hashcat`, `john`. Pivot:
`proxychains4`, `chisel`, `openvpn`, `openssh-client`, `socat`, `netcat`, `curl`.

### The CCSDS toolkit — `~/ccsds.py`

A single module is shipped to the attacker's home directory. Every guide imports from it:

```python
from ccsds import build_tc, decode_tm                 # plaintext path (sat-alpha)
from ccsds import derive_key, build_tc_enc, decode_tm_enc   # encrypted path (bravo/charlie)
```

- `build_tc(seq, fn_code, args=b"")` → a complete, valid CCSDS telecommand (header, timestamp,
  CRC). No auth — the satellite asks for none.
- `decode_tm(raw)` → a dict decoding one telemetry packet; `.sat` tells you which spacecraft
  (`alpha`/`bravo`/`charlie`) sent it, from the APID.
- `derive_key(passphrase)` → the 16-byte AES key the firmware derives (PBKDF2-HMAC-SHA256).
- `build_tc_enc(key, seq, fn, args)` / `decode_tm_enc(key, raw)` → the AES envelope used by the
  encrypted fleet nodes (bravo, charlie).

Confirm it imports:

```bash
python3 -c "import ccsds; print('build_tc:', ccsds.build_tc(1,0x03).hex())"
```
```
build_tc: 186400c0...<header+ts+crc>...
```

---

## The fleet dashboard

`fleet-ops` at **http://localhost:8080** is the operators' live view of the whole fleet. You do
not need it to complete any act — but it is where every action you take shows up on screen:
telemetry charts, the relay-topology panel, the contact-window light, and a scrolling event log.
Keep it open on a second monitor while you work; it is the recording of the engagement.

> The dashboard is the *operator's* console and is legitimately provisioned with the fleet key,
> so it can render bravo/charlie telemetry. The vulnerability you will exploit is that the same
> key is **reused across the fleet and extractable from alpha's firmware** — not that operators
> hold it.

---

## Function code reference

| Code | Name | Arguments |
|------|------|-----------|
| `0x01` | `SWITCH_POWER` | `rail (1B)`, `state (1B: 0=OFF, 1=ON)` |
| `0x02` | `SET_MODE` | `mode (1B: 0=NOMINAL, 1=SAFE, 2=EMERGENCY)` |
| `0x03` | `RESET` | *(none)* |
| `0x04` | `MEMORY_DUMP` | `address (4B big-endian)`, `length (2B big-endian)` |
| `0x05` | `DISABLE_SAFE_MODE` | *(none)* |

---

## Next Step

→ [01_ground_segment_breach.md](01_ground_segment_breach.md): enumerate the operations portal
and pull the VPN package out of a ticket that is not yours.
