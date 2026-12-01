"""
Satellite Simulator — DARK APOGEE fleet node (alpha | bravo | charlie)

One image, three instances, configured entirely by environment. Built on
ORBITAL-EXPLOIT's satellite pattern (TM broadcast loop + unauthenticated TC
listener + sgp4/TLE propagation + CCSDS framing), extended for the fleet:

  * alpha   (SAT_ENCRYPTED_TM=false): legacy, PLAINTEXT TM, leaks the fleet key
            passphrase via MEMORY_DUMP at address 0x2000, length 16.
  * bravo / charlie (SAT_ENCRYPTED_TM=true): TM and TC are AES-128-CBC encrypted
            with derive_key(SAT_KEY_PASSPHRASE) and a null IV — the SAME key as
            alpha, because the passphrase is identical fleet-wide.

Env:
  SAT_NAME, SAT_APID_BASE, SAT_NORAD, SAT_ENCRYPTED_TM, SAT_KEY_PASSPHRASE,
  BROADCAST_ADDR, TM_PORT, TC_PORT
"""
import sys, os
sys.path.insert(0, "/app")

import socket, struct, threading, time
from sgp4.api import Satrec

from ccsds import (
    build_tm_hk, build_tm_pos, build_tm_att,
    parse_tc_packet, verify_packet,
    TC_SWITCH_POWER, TC_SET_MODE, TC_RESET,
    TC_MEMORY_DUMP, TC_DISABLE_SAFE_MODE, MODE_NAMES,
)
from orbital import fetch_tle, propagate_now, is_in_sunlight
from subsystems import Subsystems
from firmware.crypto import (
    derive_key, encrypt_payload, decrypt_payload, build_memory, memory_dump,
)

# ── Config from environment ───────────────────────────────────────
NAME        = os.environ.get("SAT_NAME", "alpha")
APID_BASE   = int(os.environ.get("SAT_APID_BASE", "256"))
NORAD       = int(os.environ.get("SAT_NORAD", "25544"))
ENCRYPTED   = os.environ.get("SAT_ENCRYPTED_TM", "false").lower() == "true"
PASSPHRASE  = os.environ.get("SAT_KEY_PASSPHRASE", "R3lay-Trust-2024")
BROADCAST   = os.environ.get("BROADCAST_ADDR", "172.28.2.255")
TM_PORT     = int(os.environ.get("TM_PORT", "7000"))
TC_PORT     = int(os.environ.get("TC_PORT", "7001"))
TM_HZ       = 1.0

KEY    = derive_key(PASSPHRASE)
MEMORY = build_memory(NAME, PASSPHRASE)   # passphrase lives at 0x2000


class SatelliteNode:
    def __init__(self):
        self.name     = NAME
        self.sub      = Subsystems(NAME, 87.0 if NAME == "alpha" else 78.0)
        self.running  = False
        self.seq_hk = self.seq_pos = self.seq_att = 0
        self.position = (0.0, 0.0, 400.0)
        self.velocity = (0.0, 0.0, 0.0)

        print(f"[{NAME}] Fetching TLE for NORAD {NORAD} ...")
        l1, l2 = fetch_tle(NORAD)
        self.satrec = Satrec.twoline2rv(l1, l2)
        self.tle    = (l1, l2)
        print(f"[{NAME}] TLE ready. encrypted_tm={ENCRYPTED} apid_base=0x{APID_BASE:03X}")

        self.tm_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.tm_sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)

        self.tc_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.tc_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.tc_sock.bind(("0.0.0.0", TC_PORT))
        self.tc_sock.settimeout(0.5)
        auth = "AES-128-CBC envelope required" if ENCRYPTED else "NO AUTH (plaintext)"
        print(f"[{NAME}] TC uplink on UDP :{TC_PORT} — {auth}")

    # ── Orbital propagation ───────────────────────────────────────
    def propagate(self):
        result = propagate_now(self.satrec)
        if result:
            lat, lon, alt, vx, vy, vz = result
            self.position = (lat, lon, alt)
            self.velocity = (vx, vy, vz)
            self.sub.update(is_in_sunlight(lat, lon), lat)

    # ── Telemetry sender ──────────────────────────────────────────
    def send_tm(self):
        lat, lon, alt = self.position
        vx, vy, vz    = self.velocity
        roll  = (lat * 0.1) % 360
        pitch = (lon * 0.05) % 90
        yaw   = ((lat + lon) * 0.2) % 360

        pkts = [
            build_tm_hk (self.seq_hk,  self.sub.to_dict(), apid_base=APID_BASE),
            build_tm_pos(self.seq_pos, lat, lon, alt, vx, vy, vz, apid_base=APID_BASE),
            build_tm_att(self.seq_att, roll, pitch, yaw, apid_base=APID_BASE),
        ]
        dest = (BROADCAST, TM_PORT)
        for pkt in pkts:
            data = encrypt_payload(KEY, pkt) if ENCRYPTED else pkt
            try:
                self.tm_sock.sendto(data, dest)
            except Exception as e:
                print(f"[{self.name}] TM send error: {e}")

        self.seq_hk  = (self.seq_hk  + 1) & 0x3FFF
        self.seq_pos = (self.seq_pos + 1) & 0x3FFF
        self.seq_att = (self.seq_att + 1) & 0x3FFF

    # ── Telecommand processor ─────────────────────────────────────
    def process_tc(self, raw: bytes, src: tuple):
        plain = raw
        if ENCRYPTED:
            # bravo / charlie: TC must be an AES envelope under the fleet key.
            dec = decrypt_payload(KEY, raw)
            if not dec or not verify_packet(dec):
                print(f"[{self.name}] ⚠ TC from {src[0]}: undecryptable/invalid — DROPPED")
                return
            plain = dec
            print(f"[{self.name}] ⚠ TC from {src[0]}: decrypted OK (fleet key)")
        else:
            print(f"\n[{self.name}] ⚠ TC from {src[0]}:{src[1]}  {len(raw)}B  {raw.hex()}")

        try:
            tc = parse_tc_packet(plain)
        except Exception as e:
            print(f"[{self.name}] Malformed TC: {e}")
            return

        if not tc["crc_ok"]:
            print(f"[{self.name}] CRC mismatch — accepted anyway (no validation)")

        fn, args = tc["fn_code"], tc["args"]
        print(f"[{self.name}] fn=0x{fn:02X}  args={args.hex() if args else '(none)'}")

        if fn == TC_SWITCH_POWER:
            rail  = args[0] if len(args) > 0 else 0
            state = args[1] if len(args) > 1 else 0
            self.sub.cmd_switch_power(rail, state)
            print(f"[{self.name}] POWER rail={rail} → {'ON' if state else 'OFF'}")

        elif fn == TC_SET_MODE:
            mode = args[0] if args else 0
            self.sub.cmd_set_mode(mode)
            print(f"[{self.name}] MODE → {MODE_NAMES.get(mode, '?')}")

        elif fn == TC_RESET:
            self.sub.cmd_reset()
            print(f"[{self.name}] RESET executed")

        elif fn == TC_MEMORY_DUMP:
            # VULNERABILITY: leaks the fleet key passphrase at address 0x2000.
            addr = struct.unpack(">I", args[:4])[0] if len(args) >= 4 else 0x2000
            ln   = struct.unpack(">H", args[4:6])[0] if len(args) >= 6 else 16
            dump = memory_dump(MEMORY, addr, ln)
            print(f"[{self.name}] MEMORY DUMP 0x{addr:04X}+{ln}: {dump.hex()}")
            # Unicast dump straight back to the requester (encrypted if this node
            # encrypts its downlink, so bravo/charlie dumps need the key too).
            resp = encrypt_payload(KEY, dump) if ENCRYPTED else dump
            self.tm_sock.sendto(resp, src)

        elif fn == TC_DISABLE_SAFE_MODE:
            self.sub.cmd_disable_safe_mode()
            print(f"[{self.name}] SAFE MODE disabled")

    # ── Loops ─────────────────────────────────────────────────────
    def _tc_listener(self):
        while self.running:
            try:
                data, addr = self.tc_sock.recvfrom(4096)
                self.process_tc(data, addr)
            except socket.timeout:
                pass
            except Exception as e:
                if self.running:
                    print(f"[{self.name}] TC listener error: {e}")

    def run(self):
        self.running = True
        threading.Thread(target=self._tc_listener, daemon=True).start()
        print(f"[{self.name}] Running. TM → {BROADCAST}:{TM_PORT} @ {TM_HZ}Hz")
        while self.running:
            self.propagate()
            self.send_tm()
            time.sleep(TM_HZ)


def main():
    node = SatelliteNode()
    try:
        node.run()
    except KeyboardInterrupt:
        node.running = False
        print(f"[{NAME}] Shutdown.")


if __name__ == "__main__":
    main()
